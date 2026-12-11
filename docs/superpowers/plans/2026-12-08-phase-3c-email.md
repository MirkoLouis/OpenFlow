# Phase 3c: Email Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `send_email` jobs actually deliver. A DepEd move into `initial_eval` sends one acknowledgement email to the candidate:
- **dev:** it lands in a local Mailpit inbox (http://localhost:8025);
- **demo:** it goes through a deliberately flaky backend, so the Operations page shows retries;
- **production:** it is sent over SMTP.

Delivery is effectively-once through the job's idempotency key.

**Architecture:**
- **Templates.**
  - Email templates are seed files (`seeds/<slug>/emails/<key>.{subject.txt,html.j2,txt.j2}`).
  - Seed install writes them into a new immutable `message_templates` table, versioned with the pipeline version. A migration backfills the existing built-in DepEd versions.
  - Rendering uses Jinja2's `SandboxedEnvironment`, with autoescape for HTML and `StrictUndefined`. Compiled templates are cached in `OrgCache`.
- **Handler.** `openflow/actions/send_email.py` loads the job's application, candidate, posting, org and stage under the job's org. It renders the message and hands it to an `EmailBackend`.
- **Backends.**
  - `smtp`: stdlib `smtplib` in a thread, with a deterministic `Message-ID`.
  - `mock_api`: an idempotent "API" whose key store is the Postgres table `email_mock_deliveries`. It delivers to Mailpit over SMTP.
  - `flaky`: wraps `mock_api` and injects timeouts, 503s and dropped acknowledgements.
- **Handler wiring.** The worker builds its handler map from `EmailSettings` at startup.

**Tech Stack:**
- Jinja2 (new runtime dependency), stdlib `smtplib`/`email`, pydantic-settings;
- Mailpit (nixpkgs) in the dev shell, both apps and the tests;
- pytest with a real Mailpit subprocess.

**Spec:** `docs/superpowers/specs/2026-12-05-phase-3-background-work-design.md`. Relevant sections: "Email (slice 3c)", "Approaches → Email exactly-once", "Calls settled after the builder check" (the `mock_api` store and the template backfill), "Run and deploy" (Mailpit), and "Verification → 3c". Builds on slice 3b: `docs/superpowers/plans/2026-12-08-phase-3b-outbox-worker.md` and ADR 0010.

## Decisions made in this plan (left to the builder by the spec)

- **`mock_api` delivers to Mailpit over SMTP**, reusing the `smtp` backend's send function, not Mailpit's HTTP send API. That keeps one delivery path.
- **The `mock_api` store order is record, then send, then commit**, all in one transaction on its own connection.
  - On a conflict, the key was already delivered: it acknowledges and does not send.
  - A crash after the SMTP hand-off and before the commit resends on retry. That is the same documented window as plain SMTP (spec anti-goals), and the ADR states it.
  - The store row itself is always unique per key.
- **Dev uses `EMAIL_BACKEND=smtp`** against Mailpit (127.0.0.1:1025), so it exercises the production backend. **Demo uses `flaky`** with `EMAIL_FLAKY_RATE=0.3`, as the spec says.
- **`message_templates.content` is `jsonb`.** For email it is `{"subject": str, "html": str, "text": str}`. Slice 3d decides its document representation and may add a column.
- **Handler map.** `worker/handlers.py` gains `build_handlers(email: EmailBackend) -> Mapping[str, Handler]`. The static `HANDLERS` constant becomes the 3b-compatible default map without email (tests keep using it). The CLI builds the full map.
- **Audit.** A successful send records the audit action `email.sent` with `actor_id = NULL`, entity `application`, and `data = {"job_id", "template", "message_id"}`. The recipient address is never stored (spec: "Worker writes record audit entries with actor_id = NULL ... details include the job id").
- **Tests run a real Mailpit binary** from the dev shell on ephemeral ports. They fail, not skip, when `mailpit` is not on PATH.

## Global Constraints

- All CLAUDE.md rules:
  - forced RLS, composite same-org FKs, `uuidv7`, `timestamptz`, `CHECK` instead of ENUM;
  - `DbSession`, parameterized SQL;
  - comments on every function, loop and conditional, and 4-space indent;
  - taxonomy errors only. The guard tests walk `openflow/actions/` and `openflow/email/` too; add both to the walked set.
- Template variables, exactly: `candidate.full_name`, `job.title`, `job.department`, `org.name`, `stage.name`, `application.id`.
- Error codes:

  | Code | Kind | HTTP | Retryable | Raised when |
  |---|---|---|---|---|
  | `email.no_recipient` | validation | 422 | no | candidate email missing |
  | `email.template_missing` | internal | 500 | no | no row for (version, key) |
  | `email.template_error` | internal | 500 | no | Jinja syntax or undefined variable |
  | `dependency.smtp_unavailable` | dependency | 503 | yes | connection refused or reset, timeout, 4xx reply |
  | `dependency.smtp_rejected` | dependency | 502 | **no** | permanent 5xx, e.g. 550 |
  | `dependency.email_api_unavailable` | dependency | 503 | yes | `flaky` 503 fault |
  | `dependency.email_api_timeout` | dependency | 504 | yes | `flaky` timeout or dropped-ack fault |

  Add the area `email` to `AREAS`.
- `Message-ID` is `<{sha256(idempotency_key).hexdigest()[:32]}@openflow>`. `mock_api` and `flaky` also send the header `Idempotency-Key: <key>` on the message.
- Environment variables for `EmailSettings` (worker only, read from env; never the API `Settings`):
  - `EMAIL_BACKEND`: `smtp`, `mock_api` or `flaky`. Required.
  - `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`: required.
  - `SMTP_USER`, `SMTP_PASSWORD`: optional, and the password is a `SecretStr`.
  - `SMTP_TLS`: `none`, `starttls` or `tls`, default `starttls`.
  - `EMAIL_FLAKY_RATE`: float from 0 to 1, default `0.3`.
  - `EMAIL_FLAKY_SEED`: int, optional.
  - `EMAIL_TIMEOUT_SECONDS`: default `10`.

  A missing or invalid setting is `config.missing_setting` (exit 1). The SMTP password and rendered bodies never appear in logs or job rows.
- Mailpit runs on SMTP `127.0.0.1:1025` and the UI/API on `127.0.0.1:8025` in dev and demo. It is not in `deploy/compose.yaml`.
- `message_templates` is immutable: it gets a `forbid_mutation` row trigger and a `<table>_no_truncate` trigger, like `form_definitions`. Add it to `conftest.IMMUTABLE_TABLES`.

## Review Focus

1. **A candidate edits their name to template syntax**, such as `{{ 7*7 }}` or `{% for %}`. It must render literally: values are data, never compiled. Test `test_render_treats_values_as_data` (Task 3).
2. **HTML injection through candidate data**, such as `<script>` in `full_name`. It must be escaped in the HTML part and stay plain in the text part. Test `test_render_escapes_html_part_only` (Task 3).
3. **Mailpit or SMTP down in dev** (process not started). Jobs retry with backoff as `dependency.smtp_unavailable`, and they deliver once it is up. Test `test_smtp_down_is_retryable` (Task 4).
4. **A job enqueued before 3c, for a version whose templates were backfilled.** It must deliver. Test `test_backfilled_version_template_renders` (Task 2), plus the handler test using a backfilled version (Task 5).
5. **A dropped acknowledgement followed by a retry.** Exactly one Mailpit message and one store row. Test `test_flaky_dropped_ack_then_retry_delivers_once` (Task 4).

---

### Task 1: Seed email templates and loader validation

**Files:**
- Create:
  - `server/openflow/seeds/deped_teacher_1/emails/acknowledgement.subject.txt`
  - `server/openflow/seeds/deped_teacher_1/emails/acknowledgement.html.j2`
  - `server/openflow/seeds/deped_teacher_1/emails/acknowledgement.txt.j2`
- Modify: `server/openflow/engine/seeds.py`, adding `SeedPipeline.emails` and `_load_emails`. The loader reports a seed problem for:
  - every `send_email` action whose template lacks any of the three files;
  - any Jinja syntax error, checked with `SandboxedEnvironment().parse`.
- Modify: `server/pyproject.toml` and `uv.lock` (`uv add jinja2`).
- Test: `server/tests/engine/test_seeds.py`

**Interfaces:**
- Produces:
  - `SeedEmail` (frozen dataclass) with `key: str`, `subject: str`, `html: str` and `text: str`;
  - `SeedPipeline.emails: dict[str, SeedEmail]`.

**Template wording** (the builder owns the details; keep the variables exact):
- **Subject:** `We received your application for {{ job.title }}`.
- **Body:** greet `{{ candidate.full_name }}`; say `{{ org.name }}` received the application for `{{ job.title }}`{% if job.department %} in `{{ job.department }}`{% endif %}; say it is now in "`{{ stage.name }}`"; give the reference `{{ application.id }}`.
- **Format:** plain, no images.

- [ ] **Step 1: Write failing tests:**
  - `test_deped_seed_has_acknowledgement_email`;
  - `test_missing_email_template_is_a_seed_problem`, using a tmp seeds dir copy with the html file removed. The `SeedError` lists `deped_teacher_1: send_email template 'acknowledgement' is missing html.j2`;
  - `test_email_template_syntax_error_is_a_seed_problem`.
- [ ] **Step 2:** Run `nix develop -c bash -c 'cd server && uv run pytest tests/engine/test_seeds.py -q'`. Expected: FAIL.
- [ ] **Step 3:** Implement, and run `uv add jinja2`.
- [ ] **Step 4:** Run the full suite, ruff, ruff format --check and pyright. Expected: pass.
- [ ] **Step 5: Commit** `feat(engine): ship email templates with seeds and validate them`.

### Task 2: `message_templates`, `email_mock_deliveries`, seed install and backfill

**Files:**
- Create:
  - `server/alembic/versions/0004_email.py`;
  - `server/openflow/models/message_template.py` (`MessageTemplate`, `EmailMockDelivery`);
  - `server/openflow/repositories/message_templates.py`.
- Modify:
  - `server/openflow/services/pipelines.py`: `install_seed_pipelines` inserts one `message_templates` row per seed email;
  - `server/openflow/core/error_catalog.py`: add the `email` area and every code from Global Constraints;
  - `server/tests/test_rls.py`: both tables go in `ORG_SCOPED_TABLES` and `INSERT_FOR_OTHER_ORG`, and `message_templates` goes in `APPEND_ONLY_TABLES`;
  - `server/tests/conftest.py`: add `message_templates` to `IMMUTABLE_TABLES`.
- Test: `server/tests/test_message_templates.py`

**Migration content:**
- `message_templates`:
  - columns: `id`, `org_id`, `pipeline_version_id uuid NOT NULL`, `key text NOT NULL`, `kind text NOT NULL CHECK (kind IN ('email','document'))`, `content jsonb NOT NULL`, `created_at`;
  - `FOREIGN KEY (org_id, pipeline_version_id) REFERENCES pipeline_versions (org_id, id)`;
  - `UNIQUE (pipeline_version_id, kind, key)` and `UNIQUE (org_id, id)`;
  - an index on `(org_id, pipeline_version_id)`;
  - FORCE RLS and `org_isolation`; `openflow_app` gets `SELECT, INSERT`; the two immutability triggers.
- `email_mock_deliveries`:
  - columns: `id`, `org_id`, `idempotency_key text NOT NULL`, `message_id text NOT NULL`, `delivered_at timestamptz NOT NULL DEFAULT now()`;
  - `UNIQUE (org_id, idempotency_key)`;
  - FORCE RLS; `openflow_app` gets `SELECT, INSERT`.
  - Dev and test only; it holds no address and no body.
- **Backfill.** A frozen copy of the three acknowledgement files lives as module constants in the migration, like the frozen SQL in 0002 and 0003. It never imports app code or reads seed files.
  - For every `pipeline_versions` row whose definition contains a `send_email` action with template `acknowledgement`, insert the email row `ON CONFLICT DO NOTHING`.
  - Use the same `NO FORCE`/`FORCE` RLS wrapper as 0003's grant backfill, restored in the same transaction.
- Downgrade drops both tables.

**Interfaces:**
- Produces:
  - `repositories.message_templates.insert_template(session, *, org_id, pipeline_version_id, key, kind, content) -> UUID`;
  - `get_template(session, pipeline_version_id, kind, key) -> MessageTemplate | None`;
  - `record_mock_delivery(session, *, org_id, idempotency_key, message_id) -> bool` (True when inserted, False on conflict, via `ON CONFLICT DO NOTHING RETURNING`).

- [ ] **Step 1: Write failing tests:**
  - `test_seed_install_writes_email_templates`;
  - `test_message_templates_are_immutable` (UPDATE raises);
  - `test_cross_org_template_version_fk_rejected`;
  - `test_mock_delivery_key_is_unique_per_org`;
  - `test_backfilled_version_template_renders` (Review Focus 4):
    1. delete org A's template rows by running as owner with the trigger disabled, the way conftest does;
    2. run the migration's `BACKFILL_EMAIL_TEMPLATES_SQL` twice;
    3. assert exactly one row with the frozen content;
  - `test_rls` entries for both tables.
- [ ] **Step 2:** Run the new tests plus `tests/test_rls.py`. Expected: FAIL.
- [ ] **Step 3:** Implement. Downgrade `openflow_test` to 0003 and re-upgrade if you edit the migration after it ran (only `openflow_test`).
- [ ] **Step 4:** Run the full suite, ruff, pyright, and a `downgrade 0003` → `upgrade head` round trip on `openflow_test`. Expected: pass.
- [ ] **Step 5: Commit** `feat(db): add message_templates and email_mock_deliveries`.

### Task 3: Rendering

**Files:**
- Create: `server/openflow/email/__init__.py`, `server/openflow/email/templates.py`
- Test: `server/tests/email/__init__.py`, `server/tests/email/test_templates.py`

**Interfaces:**
- Produces:
  - `RenderedEmail` (frozen) with `subject`, `html` and `text`;
  - `EmailContext` (frozen) with `candidate_full_name`, `job_title`, `job_department: str | None`, `org_name`, `stage_name` and `application_id: UUID`, exposed to templates as nested mappings;
  - `render_email(template: Mapping[str, str], context: EmailContext) -> RenderedEmail`, which raises `email.template_error` on a syntax error or undefined variable;
  - `async load_compiled(session, org_id, pipeline_version_id, key) -> CompiledEmail`, which uses `TEMPLATE_CACHE: OrgCache` (maxsize 256, `ttl=None`) and raises `email.template_missing`.
- Two environments:
  - HTML: `SandboxedEnvironment(autoescape=True, undefined=StrictUndefined)`.
  - Subject and text: autoescape off, `StrictUndefined`.
  - Newlines in the subject collapse to spaces (header injection).

- [ ] **Step 1: Write failing tests:**
  - `test_render_fills_all_variables`;
  - `test_render_treats_values_as_data` (Review Focus 1): `full_name = "{{ 7*7 }}"` renders literally;
  - `test_render_escapes_html_part_only` (Review Focus 2);
  - `test_subject_newlines_collapse`;
  - `test_undefined_variable_is_template_error`;
  - `test_missing_template_is_template_missing`;
  - `test_compiled_template_cached_per_org`: a second load makes no DB read. Count reads with a spy on the repository function.
- [ ] **Step 2:** Run `uv run pytest tests/email -q`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full suite, ruff and pyright. Expected: pass.
- [ ] **Step 5: Commit** `feat(email): render sandboxed email templates with caching`.

### Task 4: Settings and backends (smtp, mock_api, flaky)

**Files:**
- Create:
  - `server/openflow/email/config.py` (`EmailSettings`);
  - `server/openflow/email/message.py` (`OutgoingEmail`, `build_mime`, `message_id_for`);
  - `server/openflow/email/backends.py` (`EmailBackend` protocol, `SmtpBackend`, `MockApiBackend`, `FlakyBackend`, `backend_from_settings`).
- Create: `server/tests/email/mailpit.py`, a fixture that:
  - starts `mailpit --smtp 127.0.0.1:<p1> --listen 127.0.0.1:<p2>` on ephemeral ports (check the flags with `mailpit --help`);
  - waits for `GET /api/v1/messages`;
  - offers `messages()`, `count_by_message_id(id)` and `clear()`;
  - kills the process in teardown;
  - calls `pytest.fail` if the binary is missing.
- Modify: `nix/dev-env.nix`, adding `pkgs.mailpit` to `packages`. Also add it to the inputs of the `nix flake check` pytest derivation (`nix/packaging.nix:154`, `pythonCheck "pytest" [ devEnv pkgs.postgresql_18 ]`, which becomes `[ devEnv pkgs.postgresql_18 pkgs.mailpit ]`). Otherwise the flake check's test run has no Mailpit.
- Test: `server/tests/email/test_backends.py`

**Interfaces:**
- Produces:
  - `OutgoingEmail` (frozen): `to`, `subject`, `html`, `text`, `idempotency_key`.
  - `message_id_for(key) -> str`.
  - `class EmailBackend(Protocol)` with `async def send(self, email: OutgoingEmail, *, org_id: UUID) -> str` (returns the Message-ID).
  - `SmtpBackend(settings)`: `smtplib.SMTP` or `SMTP_SSL` in `asyncio.to_thread` with `timeout=EMAIL_TIMEOUT_SECONDS`, STARTTLS when configured, and login only when `SMTP_USER` is set. Error mapping:
    - `OSError`, `SMTPServerDisconnected` and 4xx replies → `dependency.smtp_unavailable`;
    - 5xx replies (`SMTPRecipientsRefused`, `SMTPDataError` ≥ 500) → `dependency.smtp_rejected`.
  - `MockApiBackend(smtp: SmtpBackend, session_factory)`: in its own session and transaction, it sets `app.org_id`, then runs `record_mock_delivery`.
    - False: return the Message-ID without sending.
    - True: `smtp.send`, then commit. An SMTP failure rolls back the record.
  - `FlakyBackend(inner: MockApiBackend, rate: float, rng: random.Random)`. With probability `rate`, it picks one fault uniformly:
    - timeout: raise `dependency.email_api_timeout` without sending;
    - 503: raise `dependency.email_api_unavailable`;
    - dropped ack: `await inner.send(...)`, then raise `dependency.email_api_timeout`.
  - `backend_from_settings(settings, session_factory) -> EmailBackend`.

- [ ] **Step 1: Write failing tests** against a real Mailpit:
  - `test_smtp_sends_multipart_with_deterministic_message_id`;
  - `test_smtp_down_is_retryable` (Review Focus 3): point at a closed port, get `dependency.smtp_unavailable` with `retryable` true;
  - `test_smtp_550_is_not_retryable`: unit test with a fake `smtplib.SMTP` raising `SMTPRecipientsRefused({to: (550, b"no")})`;
  - `test_mock_api_second_send_same_key_does_not_resend`: 1 Mailpit message, 1 store row;
  - `test_flaky_dropped_ack_then_retry_delivers_once` (Review Focus 5): seeded rng forcing a dropped ack, then a clean call, gives 1 message and 1 row;
  - `test_settings_missing_backend_is_config_error`;
  - `test_password_not_in_repr`.
- [ ] **Step 2:** Run `uv run pytest tests/email -q`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full suite, ruff and pyright. Expected: pass.
- [ ] **Step 5: Commit** `feat(email): add smtp, mock_api and flaky backends`.

### Task 5: `send_email` handler and worker wiring

**Files:**
- Create: `server/openflow/actions/__init__.py`, `server/openflow/actions/send_email.py`
- Modify:
  - `server/openflow/worker/handlers.py` (`build_handlers`);
  - `server/openflow/cli.py`: the worker loads `EmailSettings` and builds handlers with `backend_from_settings`. A config error exits 1 with `Error [config.missing_setting]`;
  - `server/tests/test_error_guards.py`: walk `actions/` and `email/`.
- Test: `server/tests/actions/__init__.py`, `server/tests/actions/test_send_email.py`

**Interfaces:**
- Consumes:
  - the `background_jobs` row columns `application_id` and `source_transition_id`, and `payload["action"]["template"]`;
  - `pipelines.get_version`;
  - `load_compiled`, `render_email`, `EmailBackend`.
- Produces:
  - `send_email.run(session, ctx, *, backend: EmailBackend) -> None`. Bind the backend with `functools.partial` in `build_handlers`.
  - `build_handlers(email: EmailBackend | None) -> Mapping[str, Handler]`. It always includes `test_noop`, and includes `send_email` when a backend is given.
- Order inside `run`:
  1. load the application, then its candidate, posting and org, all under the job's org;
  2. no candidate email → `email.no_recipient`;
  3. take the stage from `source_transition_id`'s `to_stage` in the version definition;
  4. load and render the template;
  5. `backend.send(...)`;
  6. `audit.record(action="email.sent", actor_id=None, ...)` in the job transaction.

- [ ] **Step 1: Write failing tests**, against Mailpit with the `smtp` backend unless stated:
  - `test_deped_move_to_initial_eval_delivers_one_acknowledgement` (spec 3c):
    1. move via the API;
    2. `Worker.drain()` with `build_handlers(SmtpBackend(...))`;
    3. assert exactly 1 Mailpit message to the candidate whose subject contains the job title;
    4. assert the job is `succeeded`;
    5. assert an `email.sent` audit row with `actor_id` NULL and no address in `data`.
  - `test_flaky_backend_still_delivers_exactly_one` (spec 3c): `FlakyBackend` with a seeded rng that faults the first 2 calls, `max_attempts` default, and `run_at` forced due between drains. Assert 1 Mailpit message, 1 store row, and at least 2 `failed` attempts followed by `succeeded`.
  - `test_missing_email_dead_letters_no_recipient` (spec 3c): the job is `dead` with `last_error.code == "email.no_recipient"` and has 1 attempt.
  - `test_unhandled_until_wired`: `build_handlers(None)` leaves `send_email` queued.
  - `test_worker_cli_requires_email_settings`: run the subprocess without `EMAIL_BACKEND`. It exits 1 with `config.missing_setting`.
- [ ] **Step 2:** Run `uv run pytest tests/actions -q`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full suite, ruff and pyright. Run `tests/worker` 3 times; the 3b tests must stay green with `build_handlers`.
- [ ] **Step 5: Commit** `feat(worker): deliver send_email jobs through the configured backend`.

### Task 6: Email kill-test

**Files:**
- Create: `server/tests/actions/test_email_kill.py`
- Modify: `server/tests/worker/process_helpers.py` so it passes the `EMAIL_*`/`SMTP_*` variables through its `extra` argument only.

- [ ] **Step 1:** Write `test_kill_mid_batch_sends_each_email_once_through_flaky`, following 3b's `test_kill.py`:
  1. Seed N=20 DepEd applications for org A, each with an email.
  2. Move each to `initial_eval` via the service, which enqueues 20 `send_email` jobs.
  3. Start worker 1 with `EMAIL_BACKEND=flaky EMAIL_FLAKY_RATE=0.3 EMAIL_FLAKY_SEED=7 SMTP_HOST/PORT=<mailpit> SMTP_TLS=none SMTP_FROM=hr@demo-a.test --lease-seconds 2`. SIGKILL it once at least 5 store rows exist and at least one job is `running`.
  4. Run worker 2 with `--once` until done.
  5. Assert:
     - all 20 jobs are `succeeded`;
     - `email_mock_deliveries` has exactly 20 rows with distinct keys;
     - every one of the 20 Message-IDs is present in Mailpit at least once.

     Print Mailpit's total minus 20 (resends from the crash window); don't assert it.
- [ ] **Step 2:** Run it 5 times in a row. Expected: 5 passes.
- [ ] **Step 3: Commit** `test(worker): kill-test email delivery through the flaky backend`.

### Task 7: Run, deploy and docs

**Files:**
- Modify `process-compose.yaml` and `process-compose.demo.yaml`:
  - add a `mailpit` process: `mailpit --smtp 127.0.0.1:1025 --listen 127.0.0.1:8025`, with a readiness probe `curl -sf http://127.0.0.1:8025/api/v1/messages`;
  - `worker` depends on `mailpit` being healthy;
  - the banner adds `inbox: http://localhost:8025`.
- Modify `nix/dev-env.nix` `appEnv`:
  - dev: `EMAIL_BACKEND=smtp SMTP_HOST=127.0.0.1 SMTP_PORT=1025 SMTP_TLS=none SMTP_FROM=hr@openflow.localhost`;
  - demo: `EMAIL_BACKEND=flaky`, `EMAIL_FLAKY_RATE=0.3` and the same SMTP settings. If both apps share `appEnv`, split it or set demo overrides in `nix/apps.nix`; don't duplicate literals.
- Modify `nix/apps.nix`: Mailpit must be on PATH for both apps.
- Modify `deploy/compose.yaml`: the worker `environment:` gains `EMAIL_BACKEND`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM` and `SMTP_TLS` as `${VAR:?...}`, and `SMTP_USER`/`SMTP_PASSWORD` as `${VAR?...}` (may be empty). Mailpit is not added.
- Modify: `deploy/.env.example` (the new variables, no real secrets) and `README.md` (the inbox URL and the email backends).
- Create: `docs/decisions/0011-email-delivery.md`. It covers:
  - the backends;
  - the Message-ID and Idempotency-Key;
  - the `mock_api` store and its crash window;
  - the flaky faults;
  - template sandboxing and backfill;
  - why Mailpit is dev and demo only.

  End it with the `## AI Assistance` boxes.
- Modify: `AI_DISCLOSURE.md`, adding this session's row.

- [ ] **Step 1:** Validate both process-compose files with `process-compose up -f <file> --dry-run`, and `deploy/compose.yaml` with podman-compose `config`. Report success only; never print `deploy/.env`.
- [ ] **Step 2:** Run `nix flake check`. Expected: pass.
- [ ] **Step 3: Commit** `chore: run mailpit in dev and demo, wire email settings; add adr 0011`.
- [ ] **Step 4 (user):** In `nix run .#dev`, move a DepEd applicant to `initial_eval` and check the email at http://localhost:8025. In `nix run .#demo`, see the retries on Operations.

---

## Final verification

- `cd server && uv run pytest -q`, including `tests/email`, `tests/actions` and the two kill-tests; plus ruff and pyright.
- `cd web && npm test -- --run`. There are no web changes expected; this confirms nothing broke.
- `nix flake check`.
- The `spec-reviewer` subagent on the branch diff against this plan and the spec's 3c sections.
