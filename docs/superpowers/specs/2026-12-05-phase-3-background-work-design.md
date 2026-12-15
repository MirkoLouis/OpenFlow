# OpenFlow Phase 3: Background Work and Failure Handling Design

## Intent and why

Moving an applicant should trigger real work: an acknowledgement email to
the candidate, an appointment paper as a PDF, a notification to
evaluators, and a reminder when an application sits in a stage too long.
That work is slow and depends on other systems (SMTP, LibreOffice, the
file system), and it can fail. It must never hold a move's transaction
open, and a failed email must never roll back a hiring decision. It also
must never be lost or done twice, even when the worker is killed partway
through a batch.

The author also set a rule for the whole app, not just the queue. Every
action has proper error handling. Every failure carries a stable error
code that says what it means and where it came from (a function, a
module, or an external link), so a failure traces straight to its cause.
Not everything retries; everything is classified.

What makes phase 3 a success, in the author's words:

- **Kill-test proof:** kill the worker mid-batch, and nothing is lost or
  sent twice. This is proven by an automated test and a manual demo.
- **Visible outputs:**
  - move an applicant and see the email in a local inbox;
  - the appointment PDF is downloadable from the application;
  - evaluators see a notification in the bell.
- **Ops view:** an admin page listing jobs, failures, retries and dead
  letters, with a retry button.
- **Interview story:** ADRs and a retro on the outbox, idempotency,
  backoff and the error taxonomy.

## Goals

1. An error taxonomy across the whole app (API, services, CLI, worker).
   Every error has these fields:
   - a stable `code`;
   - an `origin` (module and function);
   - a `kind`: `validation`, `not_found`, `permission`, `conflict`,
     `internal` or `dependency`;
   - `retryable`;
   - an HTTP status where it applies.

   The fields appear in API error responses, JSON logs and the ops view.
2. A transactional outbox. A move inserts one job per `on_enter` action in
   the same transaction as the transition.
3. A worker process that claims jobs with `FOR UPDATE SKIP LOCKED` and
   leases, wakes on `LISTEN/NOTIFY`, and handles failures by kind:
   - retryable kinds get exponential backoff with jitter, then a dead
     letter;
   - non-retryable kinds go straight to a dead letter.
4. Effectively-once side effects through deterministic idempotency keys.
5. All four action types produce real outputs:
   - **`send_email`:** templates rendered and delivered to a local inbox
     (Mailpit) in dev and demo; SMTP, mock-API and flaky-fake backends.
   - **`generate_document`:** a DOCX template rendered and converted to
     PDF by LibreOffice, stored, and downloadable.
   - **`notify_role`:** in-app notifications and a bell.
   - **`remind_after_days`:** a delayed job that notifies whoever can act
     on the stage, if the application is still in it.
6. An ops view: list and filter jobs, see their attempts and error
   details, and retry dead letters.
7. A shared in-process cache, `core/cache.py`, that the worker uses for
   throughput. It replaces the ad-hoc version cache.
8. The worker is added to `nix run .#dev`, `nix run .#demo` and
   `deploy/compose.yaml`, along with Mailpit.

## Non-goals

- Editing templates in the UI, which belongs to phase 4 (configurability).
  Templates ship as seed files.
- Per-org SMTP settings and a setup wizard (phase 7). SMTP is configured
  globally through environment variables.
- S3 or object storage. Files go on a local volume.
- Languages other than English for templates.
- Redis, Celery, or any extra always-on service besides Mailpit, which
  only runs in dev and demo.
- Email to anyone other than the candidate, such as staff digests.

## Anti-goals

- **A move that fails or blocks because of an action.** Enqueueing is the
  only thing that happens in the move transaction.
- **Duplicates or losses when the worker crashes.** A killed worker loses
  nothing, and a second worker doesn't repeat completed effects. The one
  documented exception is plain SMTP in the crash window between hand-off
  and commit (see Idempotency).
- **An error that reaches a user, log or job row without a registered
  code.** Unclassified exceptions become `internal.unexpected` with their
  origin captured, and they are counted as a defect.
- **The worker or ops view crossing tenants.** Job rows carry `org_id`
  under forced RLS. The worker acts on each job only under that job's
  org.
- **Secrets in logs or job rows**, such as SMTP passwords or candidate
  data beyond ids. Rendered email bodies are not stored in job rows.

## Constraints

- All Phase 1 and 2 rules from CLAUDE.md apply:
  - forced RLS;
  - composite same-org FKs;
  - `uuidv7` keys;
  - `timestamptz`;
  - `CHECK` instead of ENUM;
  - `DbSession`;
  - `require(...)` on every route;
  - an audit entry for every service write;
  - definer functions owned by `openflow_auth`.
- Postgres is the only queue. There is no Redis.
- The worker runs as `openflow_app`. It never bypasses RLS except through
  narrowly scoped `SECURITY DEFINER` functions owned by `openflow_auth`.
- Nix-built. LibreOffice and Mailpit come from nixpkgs, the server image
  gains LibreOffice, and a separate worker container uses the same image.
- The one-command apps stay one command. The worker and Mailpit are
  process-compose processes.
- The kill-test runs in the test suite, not only by hand.

## Approaches

### Queue and worker

- **A. A hand-built Postgres outbox with a worker process (chosen).** A
  `jobs` table under forced RLS. The move inserts jobs in its transaction.
  A definer claim function uses `SKIP LOCKED` across orgs with leases.
  Workers wake on `LISTEN/NOTIFY` and also poll as a fallback. Retry and
  dead-letter behaviour follows the taxonomy.
  - Gives full control over RLS, leases, idempotency and the taxonomy,
    and makes the strongest interview story.
  - Costs a few hundred lines of queue code.
- **B. procrastinate (a Postgres queue library).** It has the mechanics
  built in, but its tables and workers ignore our forced RLS and per-org
  context and know nothing of the taxonomy. We'd spend the effort adapting
  around it. Rejected.
- **C. Celery with Redis.** It adds a service for self-hosters, and it
  can't enqueue inside the move transaction. Rejected.

### Email exactly-once

- **A. Effectively-once through idempotency keys (chosen).** Each action
  gets a deterministic key, `<transition_id>:<action_index>`. HTTP-API
  backends and the flaky fake receive it as an `Idempotency-Key` header.
  SMTP gets a deterministic `Message-ID` built from it.
  - The kill-test proves no duplicates on the fake and API path.
  - Over SMTP, a crash between hand-off and commit can still cause one
    duplicate. Many mail clients collapse a repeated `Message-ID`. The ADR
    documents this.
- **B. At-most-once.** A crash can lose an email. Rejected.
- **C. At-least-once over SMTP.** It may duplicate. Rejected.

### Caching

- **An in-process, org-keyed LRU in `core/cache.py` (chosen).**
  Immutable data is cached without expiry. Mutable lookups get a short TTL
  and are invalidated in-process on writes.
- **Redis (rejected by the author).** It is extra operational overhead for
  slowly changing data. Nothing in the design prevents moving to it later.

## Design (decided)

### Error taxonomy (slice 3a, whole app)

- `core/errors.py` becomes a registry. Each error code is declared once as
  an `ErrorSpec` with these fields:
  - `code`, a dotted name such as `move.gate_failed`, `email.no_recipient`,
    `dependency.smtp_unavailable` or `internal.unexpected`;
  - `kind`;
  - `retryable`;
  - `http_status`;
  - a default message;
  - the owning `module`.

  Raising takes a registered spec. An unregistered code fails a test (an
  import-time check plus a test that walks every `raise`).
- **Origin.** `module` comes from the spec. `function` is captured from
  the raise site (the frame that raised). For unexpected exceptions, it is
  captured from the innermost frame inside the `openflow` package.
- **Kinds.** `dependency` means a link: an external system was
  unreachable, slow or rejected the call. `internal` means a function or
  module defect. `validation`, `not_found`, `permission` and `conflict`
  are caller-side.
- **Retry rule.** `dependency` errors default to `retryable=true`, because
  timeouts, 5xx responses and connection refusals are transient. A
  dependency rejection that is permanent, such as SMTP 550 for an invalid
  mailbox, is registered with `retryable=false`.
- **API errors.** The response shape grows but stays compatible:
  `{"error": {"code", "message", "details", "kind", "retryable", "origin": {"module", "function"}, "request_id"}}`.
  The existing codes are renamed into the dotted namespace, with a mapping
  table in the ADR. The frontend switches on the new codes.
  - Production responses omit `origin.function` for `internal` errors, so
    code structure isn't exposed. Logs always carry it.
- **Logs.** Every error log line carries `code`, `kind`, `retryable`,
  `origin.module`, `origin.function`, `request_id` or `job_id`, and
  `org_id`.
- **CLI.** CLI commands print `Error [<code>]: <message>` and exit with a
  non-zero code that maps from the kind.

### Outbox and worker (slice 3b)

- **The `jobs` table** (org-scoped, forced RLS) has these columns:
  - `id`, `org_id`;
  - `kind`, with a `CHECK` on the action types plus `test_noop`;
  - `payload jsonb`, which holds ids only;
  - `idempotency_key text`, `UNIQUE (org_id, idempotency_key)`;
  - `status`, with a `CHECK` on `queued`, `running`, `succeeded`, `dead`
    and `cancelled`;
  - `attempts`, `max_attempts` (default 6);
  - `run_at`, `locked_until`, `locked_by`;
  - `last_error jsonb`, which holds the taxonomy fields;
  - `source_transition_id`, a composite FK;
  - `created_at`, `updated_at`, `finished_at`.

  Indexes cover `(status, run_at)` for claiming and the FKs.
- **The `job_attempts` table** (append-only) has one row per attempt:
  `job_id`, `attempt`, `started_at`, `finished_at`, `outcome`, `error
  jsonb` and `worker_id`. The ops view uses it to show history.
- **Enqueue.** `move_application` inserts one job per `on_enter` action of
  the target stage, with key `<transition_id>:<index>`, then runs
  `NOTIFY openflow_jobs`. For `remind_after_days`, `run_at` is
  `now() + days`.
- **Claim.** `jobs_claim(p_worker text, p_limit int, p_lease interval)` is
  `SECURITY DEFINER`, owned by `openflow_auth`, with `search_path` pinned.
  - It selects due jobs where `status = 'queued' AND run_at <= now()`, or
    `status = 'running' AND locked_until < now()` (a lease that expired
    after a crash).
  - It uses `ORDER BY run_at FOR UPDATE SKIP LOCKED LIMIT p_limit`, sets
    `running`, `locked_by` and `locked_until = now() + lease`, increments
    `attempts`, and returns `(id, org_id)`.
  - The worker then processes each job in its own transaction with
    `app.org_id` set to that job's org.
- **Completion.** Each action records its side effect and its job outcome
  in one transaction where the effect is internal (documents,
  notifications), so those are exactly-once. External effects (email) go
  through idempotency keys.
- **Failure.** The handler maps the raised taxonomy error as follows:
  - retryable and `attempts < max_attempts` → `queued` with
    `run_at = now() + backoff`, where
    `backoff = min(30s * 2^(attempts-1), 1h) ± 20% jitter`;
  - otherwise → `dead`.

  Every attempt writes a `job_attempts` row.
- **Lease renewal.** Long actions, such as LibreOffice, extend
  `locked_until` while they run. The default lease is 2 minutes.
- **Shutdown.** On SIGTERM, the worker stops claiming and finishes or
  releases its in-flight jobs. On SIGKILL, the lease expiry recovers them.
- **The worker command** is `openflow worker`. It takes `--concurrency`
  (default 4) and `--once` (for tests), logs JSON, and has a health file or
  heartbeat for process-compose readiness.
- **The kill-test** is automated:
  1. Enqueue N email jobs against the flaky fake with idempotency.
  2. Start a worker subprocess and SIGKILL it partway through.
  3. Start a second worker.
  4. Assert that every job is `succeeded`, that the fake recorded each
     idempotency key exactly once, and that no job is still `running`.

### Email (slice 3c)

- **Templates** are seed files per pipeline:
  `seeds/<slug>/emails/<template>.{subject.txt,html.j2,txt.j2}`. They are
  installed into the `message_templates` table with these columns:
  `org_id`, `pipeline_version_id`, `key`, `kind` (`email` or `document`),
  `content` (text or bytes reference), `created_at`.
  - Templates are immutable and versioned with the pipeline version, like
    forms.
  - The publish validator checks that every `send_email` and
    `generate_document` template exists.
- **Rendering** uses the sandboxed Jinja2 environment
  (`jinja2.sandbox.SandboxedEnvironment`, autoescape for HTML). Variables:
  - `candidate.full_name`;
  - `job.title`, `job.department`;
  - `org.name`;
  - `stage.name`;
  - `application.id`.

  A template error is `email.template_error` (internal, not retryable).
- **Recipient.** The recipient is the candidate's email. A missing email
  is `email.no_recipient` (validation, not retryable).
- **Backends** are chosen by `EMAIL_BACKEND`:
  - `smtp` (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`,
    `SMTP_FROM`, `SMTP_TLS`). It sends a deterministic `Message-ID` of
    `<key-hash>@openflow`;
  - `mock_api`, an HTTP API with `Idempotency-Key` that also feeds
    Mailpit;
  - `flaky`, which wraps `mock_api` and injects faults: timeouts,
    503 responses, and dropped acknowledgements (the effect happened but
    the response was lost). The fault rates come from `EMAIL_FLAKY_RATE`
    and are seedable for tests.
- **Dev and demo** run Mailpit as a process-compose process:
  - SMTP on 1025, with its web inbox at `http://localhost:8025`;
  - `nix run .#demo` uses `flaky` over Mailpit, so the retries show up in
    the ops view.

### Documents (slice 3d)

- DOCX templates are seed files (`seeds/<slug>/documents/<template>.docx`),
  installed like the email templates.
- They are rendered with `docxtpl` and converted with
  `soffice --headless --convert-to pdf`. Each conversion uses its own
  temporary profile directory and a timeout:
  - a timeout or crash is `dependency.libreoffice_failed` (retryable);
  - a template error is `document.template_error` (not retryable).
- **The `documents` table** (org-scoped, forced RLS) has `id`, `org_id`,
  `application_id`, `template_key`, `storage_path`, `size`, `sha256`,
  `created_by_job_id` (unique), and `created_at`.
  - The unique job id plus writing the row and the job outcome in one
    transaction make it exactly-once. The file is written to a temporary
    path, renamed into place before commit, and an orphaned file is
    harmless.
- **Storage** is `FILE_STORAGE_DIR` (default `./.files` in dev,
  `./.demo-data/files` in demo, a volume in Compose). Paths are resolved
  and confined to the base directory.
- **Download:** `GET /api/applications/{id}/documents` and
  `GET /api/documents/{id}/download` require the `document.view`
  permission and application scope. The application panel lists the
  documents with a download link.

### Notifications and reminders (slice 3e)

- **The `notifications` table** (org-scoped, forced RLS) has `id`,
  `org_id`, `user_id`, `kind`, `title`, `body`, `link` (an app route),
  `created_by_job_id`, `read_at`, and `created_at`, with
  `UNIQUE (created_by_job_id, user_id)` for exactly-once.
- **`notify_role{role}`** goes to users holding that role who also have
  `application.view` scope on the application.
- **`remind_after_days{days}`** fires `days` after entering the stage.
  - If the application has already left that stage (its latest transition
    no longer enters it), the job succeeds as a no-op, with code
    `reminder.stale` in the attempt log.
  - Otherwise it notifies users who could act on the stage: users who hold
    `application.move`, are in `application.move` scope, and hold one of
    the stage's allowed roles (any role when the list is empty).
- **API:**
  - `GET /api/notifications` (yours, newest first, unread count);
  - `POST /api/notifications/{id}/read`;
  - `POST /api/notifications/read-all`.

  These use the `authenticated()` guard.
- **UI:** a bell in the AppShell with an unread badge, plus a dropdown
  list. The panel refreshes on focus and on an interval of about 30
  seconds; there is no websocket in this phase.
- **Seed demo:** the Tech job's `job_team` gets the evaluator, so the Tech
  notify-evaluator action has a recipient. The phase 2 rule was that the
  team was empty; this is an intentional change for the demo, and the
  negative path is kept by another evaluator who is not on the team.

### Ops view (slice 3b, extended in 3c–3e)

- The `jobs.view` and `jobs.retry` permissions are added to the registry
  and granted to `owner` and `hr_admin` at `all` scope.
- **API:**
  - `GET /api/jobs-queue` with filters for status, kind, code, application
    and date, paginated;
  - `GET /api/jobs-queue/{id}`, returning the job, its attempts and the
    last error with taxonomy fields;
  - `POST /api/jobs-queue/{id}/retry`, allowed only for `dead` jobs. It
    resets the job to `queued`, sets `run_at = now()` and adds
    `max_attempts += 3`, and writes an audit entry.

  `/api/jobs` is already used for job postings, hence `jobs-queue`.
- **UI:** an "Operations" page with:
  - counts by status;
  - a table showing kind, application, status, attempts, last error code
    and origin, and next run;
  - an expandable attempt history;
  - a retry button on dead letters.

### Cache (with 3b)

- `core/cache.py` provides `OrgCache(name, maxsize, ttl: float | None)`
  with `get(org_id, key)`, `set(...)`, `get_or_load(org_id, key, loader)`
  and `invalidate(org_id, key | None)`.
  - Everything is keyed by org, so entries can't be shared across tenants.
    A read still goes through the RLS probe pattern from `get_version`:
    a cached entry is served only once RLS confirms the caller can see it.
- What uses it:
  - pipeline versions (moved here from `services/pipelines.py`);
  - compiled email templates and DOCX bytes, keyed by version and
    template, with no TTL.
- Nothing that decides access uses it. The role-holder lookup for
  notifications reads the database for every job (changed in 3e, ADR 0013).

### Run and deploy

- `process-compose.yaml` and `process-compose.demo.yaml` gain `worker`
  (`openflow worker`) and `mailpit` processes. The banner adds the inbox
  URL.
- `deploy/compose.yaml` gains a `worker` service (same image, command
  `openflow worker`) and a `files` volume. Mailpit is not part of the
  production bundle; SMTP is configured by environment.
- The server image adds LibreOffice (`libreoffice-fresh` or
  `libreoffice-still` from nixpkgs, headless) and fonts. The image size
  grows, and the ADR records it.

### Verification (each slice's plan names its checks)

- **3a:** every API error response and every error log line carries the
  taxonomy fields. A test fails on an unregistered code. A test walks the
  routes and services for bare `raise` of non-taxonomy errors.
- **3b:**
  - the kill-test;
  - lease expiry recovery;
  - backoff schedule;
  - a non-retryable error goes straight to dead;
  - retry from the ops view;
  - RLS: the worker can't act on another org's job, and org A can't see
    org B's jobs;
  - concurrency: two workers never run the same job.
- **3c:**
  - a DepEd move to `initial_eval` delivers exactly one acknowledgement to
    Mailpit;
  - with the flaky backend, it still delivers exactly one, while the
    attempts show retries;
  - a missing email address dead-letters with `email.no_recipient`.
- **3d:** a move to `appointment` produces one downloadable PDF. A
  LibreOffice timeout is retried, then dead-lettered.
- **3e:**
  - evaluators on the team get one notification;
  - an evaluator off the team gets none;
  - a reminder fires after `days`, and a stale reminder is a no-op.
- **Manual:**
  - In `nix run .#demo`, move applicants and see the inbox, the PDF, the
    bell and the ops view.
  - Kill the worker in the process-compose TUI while a batch runs, and
    show that no email is lost or duplicated.

## Calls settled after the builder check (author's calls, check these)

- Worker writes record audit entries with `actor_id = NULL`;
  `audit.record` already allows it. The details include the job id.
- Existing orgs and pipeline versions:
  - a migration backfills the templates for the built-in seed pipeline
    versions;
  - a migration grants `jobs.view` and `jobs.retry` to existing
    `owner` and `hr_admin` roles.

  Adding templates doesn't change the immutable version rows themselves.
- A reminder is stale when the application's latest transition is no
  longer the job's `source_transition_id`.
- The `mock_api` email backend keeps its own idempotency-key store,
  because Mailpit doesn't dedupe. That store lives in Postgres
  (`email_mock_deliveries`, unique on the key), outside the worker
  process, so it survives a killed worker and the kill-test can check it.
  It is dev and test only, and production uses `smtp`.
- The worker reads roles and grants for every job, so a revocation applies
  from the next lookup. (Changed in 3e: a 60-second cache was first
  accepted here.)

## Left to the builder

- The exact dotted code names beyond the examples, and the renaming table
  for the existing codes.
- Internal names: the worker's loop structure, the module split under
  `openflow/worker/` and `openflow/actions/`, and the repository layout.
- Mailpit's HTTP API versus its SMTP endpoint for `mock_api`.
- The ops view's styling and table component.
- Template wording for the acknowledgement email and the appointment
  paper.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
