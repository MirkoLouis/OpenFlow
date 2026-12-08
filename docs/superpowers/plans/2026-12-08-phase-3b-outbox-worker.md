# Phase 3b: Outbox, Worker and Ops View Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A move enqueues one background job per `on_enter` action in its
own transaction, and a separate `openflow worker` process runs those jobs
with leases, retries with backoff, dead letters and effectively-once
effects. Admins see and retry jobs on an Operations page.

**Architecture:**
- **Outbox.** `background_jobs` (org-scoped, forced RLS) is written by
  `services/moves.py` in the move transaction, followed by
  `pg_notify('openflow_jobs', '')`.
- **Claim.** A `SECURITY DEFINER` function owned by `openflow_auth`
  claims due jobs across orgs with `FOR UPDATE SKIP LOCKED` and a lease,
  and recovers expired leases. The worker then processes each job as
  `openflow_app` under that job's `app.org_id`.
- **Fence.** The completion `UPDATE` only matches while the row is still
  `running` and `locked_by` this worker. A worker that lost its lease
  rolls back, so internal effects stay exactly-once.
- **Handlers.** A registry maps job kind to an async handler. 3b ships
  only `test_noop`. The worker claims only kinds it has handlers for, so
  `send_email`, `generate_document`, `notify_role` and
  `remind_after_days` jobs stay `queued` until slices 3c–3e add them.
- **Cache.** `core/cache.py` (`OrgCache`) replaces the ad-hoc pipeline
  version cache.

**Tech Stack:** FastAPI, SQLAlchemy async + psycopg 3 (`AsyncConnection.notifies(timeout=...)`
for LISTEN), Typer, structlog, pytest (subprocess kill-test with a
`ThreadingHTTPServer` sink), React + TanStack Query.

**Spec:** `docs/superpowers/specs/2026-12-05-phase-3-background-work-design.md`
(sections "Outbox and worker (slice 3b)", "Ops view", "Cache (with 3b)",
"Run and deploy" for the worker only, "Verification" 3b).

## Decisions made for this plan (user-approved 2026-12-08)

- **Table names:** the spec's `jobs` table already exists (job postings).
  The queue tables are `background_jobs` and `background_job_attempts`.
- **Kinds without a handler** stay `queued`: `background_jobs_claim`
  takes the worker's handled kinds.
- **3b kill-test** runs `test_noop` jobs that POST to a test-only HTTP
  sink (`OPENFLOW_TEST_NOOP_SINK_URL`) with an `Idempotency-Key` header.
  3c reuses the same harness for email.
- **Permission keys** stay `jobs.view` and `jobs.retry`, area
  `Operations`.

## Assumptions (state, not ask)

- `background_jobs` gets an extra nullable `application_id` column
  (composite FK) beyond the spec's column list. The ops view filters and
  links by application, and a JSON path filter would need an expression
  index anyway.
- `payload` holds `{"application_id", "stage_key", "action_index",
  "action": {...the on_enter action as declared...}}`. The action config
  (template key, role key, days) is pipeline data, not candidate data or
  secrets.
- Worker status changes are not written to `audit_log`.
  `background_job_attempts` is their append-only trail, and the move's
  own audit row lists the enqueued job ids. ADR 0010 records this as an
  audit exception next to ADR 0004's. The ops retry does write an audit
  entry, as the spec requires.
- The worker reads `DATABASE_URL` directly from the environment, like
  the CLI reads `MIGRATION_DATABASE_URL`. It must not require the API's
  settings (`ALLOWED_ORIGINS`).
- Mailpit is out of 3b (it ships with 3c). Only the `worker` process and
  service are added.

## Global Constraints

- All CLAUDE.md DB rules:
  - `uuid DEFAULT uuidv7()`, `timestamptz`, `text`, `CHECK` not ENUM;
  - `org_id uuid NOT NULL REFERENCES orgs(id)`, RLS `ENABLE` + `FORCE`
    + `org_isolation`;
  - composite same-org FKs, with every FK indexed;
  - definer functions owned by `openflow_auth` with
    `SET search_path = public, pg_temp` and schema-qualified tables;
  - parameterized SQL only.
- `background_jobs.kind` CHECK: `send_email`, `generate_document`,
  `notify_role`, `remind_after_days`, `test_noop`.
- `background_jobs.status` CHECK: `queued`, `running`, `succeeded`,
  `dead`, `cancelled`. `max_attempts` defaults to 6.
- `background_job_attempts.outcome` CHECK: `succeeded`, `failed`,
  `lease_expired`, `released`.
- Idempotency key: `<transition_id>:<action_index>`, with
  `UNIQUE (org_id, idempotency_key)`. `remind_after_days` gets
  `run_at = now() + days`. Every time comes from the DB's `now()`, never
  from Python's clock.
- Backoff: `min(30s * 2^(attempts-1), 1h) ± 20%` uniform jitter.
- Default lease 120 s, renewed every lease/3 while a job runs.
  `--concurrency` defaults to 4.
- NOTIFY channel `openflow_jobs`. Poll fallback every 5 s.
- `last_error` JSON:
  `{"code", "kind", "retryable", "message", "details", "origin": {"module", "function"}}`.
  It never holds secrets, rendered bodies or candidate fields.
- Ops retry: allowed only for `dead` jobs. It sets `queued`,
  `run_at = now()`, `max_attempts += 3`, clears the lock, and writes the
  audit action `background_job.retry`.
- `jobs.view` and `jobs.retry` go to `owner` and `hr_admin` at `all`
  only. The viewer preset (every `*.view` key) must not get `jobs.view`.
- Routes: `GET /api/jobs-queue`, `GET /api/jobs-queue/{job_id}`,
  `POST /api/jobs-queue/{job_id}/retry`.
- Error codes: only registered `ErrorSpec`s (3a guard tests apply to the
  new `worker/` package too).

## Review Focus

1. **Database restarts under a running worker.** The worker logs
   `dependency.database_unavailable` and keeps looping after a pause. It
   doesn't exit, and the jobs run once the DB is back. Test:
   `test_worker_survives_claim_database_error` (Task 4).
2. **A lost NOTIFY** (the listener connection dropped, or a job became
   due by `run_at` with no notify). The poll fallback still runs it.
   Test: `test_poll_fallback_runs_due_job_without_notify` (Task 5).
3. **Double-clicked or concurrent retry** in the ops view. The second
   call gets 409 `background_job.not_dead` and `max_attempts` grows
   only once. Test: `test_retry_twice_second_is_conflict` (Task 6).
4. **A job id from another org** in the ops detail or retry URL returns
   404, not 403, and leaks nothing. Test:
   `test_other_org_job_is_404_for_detail_and_retry` (Task 6).
5. **SIGTERM while a slow job runs.** The job finishes within the grace
   period and is `succeeded`, not stuck `running`. Past the grace
   period, it is released back to `queued`. Tests:
   `test_sigterm_finishes_in_flight_job` and
   `test_shutdown_grace_releases_job` (Task 5).

---

### Task 1: `core/cache.py` and the pipeline version cache on it

**Files:**
- Create: `server/openflow/core/cache.py`
- Modify: `server/openflow/services/pipelines.py` (drop `_version_cache`,
  `_cache_put` and `VERSION_CACHE_MAXSIZE`; `clear_version_cache` becomes
  `VERSION_CACHE.clear()`, and its callers in tests are updated)
- Test: `server/tests/test_cache.py`; the existing
  `tests/test_engine_rls.py`/`tests/test_moves.py` version cache tests
  still pass unchanged

**Interfaces:**
- Produces:
  - `class OrgCache[V]` with
    `__init__(self, name: str, maxsize: int, ttl: float | None, clock: Callable[[], float] = time.monotonic)`;
  - `get(org_id: UUID, key: Hashable) -> V | None`;
  - `set(org_id: UUID, key: Hashable, value: V) -> None`;
  - `async get_or_load(org_id: UUID, key: Hashable, loader: Callable[[], Awaitable[V]]) -> V`;
  - `invalidate(org_id: UUID, key: Hashable | None = None) -> None`
    (None drops the whole org);
  - `clear() -> None`.

  Module function `clear_all_caches() -> None` clears every `OrgCache`
  created in the process (for tests). In `services/pipelines.py`:
  `VERSION_CACHE: OrgCache[LoadedVersion]` (`maxsize=256`, `ttl=None`).

- [ ] **Step 1: Write failing tests** in `tests/test_cache.py`:
  - `test_entries_are_scoped_by_org`: `set(org_a, "k", 1)`, then
    `get(org_b, "k") is None`.
  - `test_lru_evicts_least_recent`: maxsize 2; set a, set b, get a,
    set c, then `get(b) is None` and `get(a) == ...`.
  - `test_ttl_expires_with_fake_clock`: ttl 60 with an injected clock.
    Present at t+59, `None` at t+61.
  - `test_get_or_load_calls_loader_once`: a counter loader is awaited
    twice; the count is 1.
  - `test_invalidate_key_and_org`: `invalidate(org, "k")` drops one key;
    `invalidate(org)` drops all of that org and keeps the other org's.
  - `test_clear_all_caches`.
- [ ] **Step 2:** Run `nix develop -c bash -c 'cd server && uv run pytest tests/test_cache.py -q'`.
  Expected: FAIL (module missing).
- [ ] **Step 3:** Implement `OrgCache` with one `OrderedDict[(org_id, key), (stored_at, value)]`
  and a module-level `weakref.WeakSet` of instances for `clear_all_caches`.
- [ ] **Step 4:** Rewrite `get_version` in `services/pipelines.py`:
  - probe `find_version_org`;
  - when the probe sees the row, serve `VERSION_CACHE.get(probed_org, version_id)`;
  - on a miss, read the row and `VERSION_CACHE.set(row.org_id, ...)`.

  The behaviour is unchanged: an entry is served only after the RLS
  probe, and only under the org that owns it.
- [ ] **Step 5:** Run `uv run pytest -q`, `uv run ruff check`, `uv run pyright`.
  Expected: all pass, 0 errors.
- [ ] **Step 6: Commit** `refactor(core): add org-keyed OrgCache and move the version cache onto it`.

### Task 2: Schema, permissions and error codes

**Files:**
- Create: `server/alembic/versions/0003_background_jobs.py`
- Create: `server/openflow/models/background_job.py` (`BackgroundJob`,
  `BackgroundJobAttempt`), and export them in `models/__init__.py`
- Modify: `server/openflow/core/permissions.py`: add
  `("Operations", "jobs.view", "View background jobs", "See queued, failed and dead background jobs.")`
  and `("Operations", "jobs.retry", "Retry background jobs", "Requeue dead background jobs.")`.
  `jobs.retry` depends on `jobs.view` through the existing rule.
- Modify: `server/openflow/services/roles.py`: keep `jobs.view` out of
  the viewer preset (`is_view_key` plus an `OPERATIONS_KEYS` exclusion).
  Recruiter, hiring manager and evaluator get nothing new.
- Modify: `server/openflow/core/error_catalog.py`: add the area
  `background_job` and these specs:
  - `BACKGROUND_JOB_NOT_DEAD = ("background_job.not_dead", "conflict", 409, "Only dead jobs can be retried", "background_job")`;
  - `BACKGROUND_JOB_LEASE_EXPIRED = ("background_job.lease_expired", "internal", 500, "The worker stopped before finishing the job", "background_job", retryable=True)`;
  - `BACKGROUND_JOB_LEASE_LOST = ("background_job.lease_lost", "conflict", 409, "The job lease was taken over by another worker", "background_job")`;
  - `DEPENDENCY_TEST_SINK_FAILED = ("dependency.test_sink_failed", "dependency", 502, "The test sink did not acknowledge", "dependency")`.
- Modify: `server/tests/test_rls.py`: add both tables to
  `ORG_SCOPED_TABLES` and `INSERT_FOR_OTHER_ORG`, and put
  `background_job_attempts` in `APPEND_ONLY_TABLES`.
- Test: `server/tests/test_background_jobs_schema.py`,
  `server/tests/test_permissions.py`, `server/tests/test_role_invariants.py`
  (extend)

**Migration content (decisions the implementer cannot make alone):**
- `ALTER TABLE stage_transitions ADD CONSTRAINT stage_transitions_org_id_id_key UNIQUE (org_id, id)`.
- `background_jobs` columns:
  - `id`, `org_id`, `kind`, `payload jsonb NOT NULL DEFAULT '{}'`;
  - `idempotency_key text NOT NULL`, `status text NOT NULL DEFAULT 'queued'`;
  - `attempts int NOT NULL DEFAULT 0 CHECK (attempts >= 0)`,
    `max_attempts int NOT NULL DEFAULT 6 CHECK (max_attempts > 0)`;
  - `run_at timestamptz NOT NULL DEFAULT now()`, `locked_until timestamptz`,
    `locked_by text`, `last_error jsonb`;
  - `application_id uuid`, `source_transition_id uuid`;
  - `created_at`/`updated_at timestamptz NOT NULL DEFAULT now()`,
    `finished_at timestamptz`.

  Constraints:
  - `UNIQUE (org_id, idempotency_key)`, `UNIQUE (org_id, id)`;
  - `FOREIGN KEY (org_id, application_id) REFERENCES applications (org_id, id)`;
  - `FOREIGN KEY (org_id, source_transition_id) REFERENCES stage_transitions (org_id, id)`;
  - the two CHECKs from Global Constraints;
  - `CHECK ((status = 'running') = (locked_by IS NOT NULL))`.

  Indexes:
  - `(status, run_at)`;
  - `(org_id, application_id)`, `(org_id, source_transition_id)`;
  - `(org_id, created_at DESC)` for the ops list.
- `background_job_attempts` columns: `id`, `org_id`, `job_id`, `attempt int`,
  `started_at`, `finished_at`, `outcome`, `error jsonb`, `worker_id text`.
  - `FOREIGN KEY (org_id, job_id) REFERENCES background_jobs (org_id, id)`;
  - `UNIQUE (job_id, attempt, outcome)`, and an index on `(org_id, job_id)`.
- Grants:
  - `openflow_app`: `SELECT, INSERT, UPDATE` on `background_jobs` (no
    DELETE) and `SELECT, INSERT` on `background_job_attempts`;
  - `openflow_auth`: `SELECT, UPDATE` on `background_jobs` and `INSERT`
    on `background_job_attempts`.
- Three definer functions, `LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp`,
  each `OWNER TO openflow_auth` with `EXECUTE` granted to `openflow_app`:
  1. `background_jobs_claim(p_worker text, p_kinds text[], p_limit int, p_lease interval) RETURNS TABLE (id uuid, org_id uuid)`:
     - **(a)** For `running` rows with `locked_until < now()` and
       `attempts >= max_attempts`: set `dead`, `finished_at = now()`,
       `last_error` = the `background_job.lease_expired` JSON, clear the
       lock, and insert a `lease_expired` attempt row.
     - **(b)** For the other expired `running` rows that the claim picks
       up: first insert a `lease_expired` attempt row for their previous
       attempt.
     - **(c)** Claim
       `WHERE kind = ANY(p_kinds) AND ((status='queued' AND run_at <= now()) OR (status='running' AND locked_until < now())) ORDER BY run_at FOR UPDATE SKIP LOCKED LIMIT p_limit`,
       then set `running`, `locked_by`, `locked_until = now() + p_lease`,
       `attempts + 1` and `updated_at`.
  2. `background_jobs_extend_lease(p_worker text, p_job_ids uuid[], p_lease interval) RETURNS SETOF uuid`:
     updates only rows still `running` and `locked_by = p_worker`.
  3. `background_jobs_release(p_worker text, p_job_ids uuid[]) RETURNS SETOF uuid`:
     for the worker's running rows, sets `queued`, `run_at = now()`,
     `attempts - 1` and clears the lock. It inserts a `released` attempt
     row with the pre-decrement attempt number.
- Backfill: `INSERT INTO role_grants ... SELECT r.id, r.org_id, k, 'all' FROM roles r CROSS JOIN (VALUES ('jobs.view'), ('jobs.retry')) ... WHERE r.key IN ('owner','hr_admin') ON CONFLICT DO NOTHING`.
  Use the migration's own frozen literals, not app imports.
- Downgrade drops it all in reverse order.

- [ ] **Step 1: Write failing tests** in `tests/test_background_jobs_schema.py`:
  - `test_claim_function_owned_by_auth_role` (`pg_proc.proowner` is `openflow_auth` for all three; `prosecdef` true; `proconfig` contains `search_path=public, pg_temp`);
  - `test_job_cross_org_application_fk_rejected` and `test_job_cross_org_transition_fk_rejected`: as the owner (RLS off for FK checks), insert a job for org A that points at org B's application or transition. Expect an IntegrityError naming the composite FK;
  - `test_attempt_cross_org_job_fk_rejected`;
  - `test_duplicate_idempotency_key_rejected`;
  - `test_app_role_cannot_delete_jobs` (permission denied);
  - `test_running_requires_locked_by` (the CHECK).

  Extend the permission and role tests:
  - `test_jobs_permissions_registered` (`REGISTRY["jobs.retry"].depends_on == ("jobs.view",)`);
  - `test_viewer_preset_has_no_jobs_view`;
  - `test_owner_and_hr_admin_get_jobs_permissions`;
  - `test_migration_backfills_jobs_grants_for_existing_roles`: create
    an org at revision 0002, upgrade, and check the grants. If a
    downgrade/upgrade fixture is too costly, use an owner-session check
    that the `ON CONFLICT` backfill SQL is idempotent when re-run.
- [ ] **Step 2:** Run the new tests plus `tests/test_rls.py`. Expected: FAIL.
- [ ] **Step 3:** Write the migration, models, registry, preset and catalog changes.
- [ ] **Step 4:** Run `uv run pytest -q && uv run ruff check && uv run pyright`.
  Expected: all pass. `test_rls` covers both new tables (read isolation
  and the cross-org insert).
- [ ] **Step 5: Commit** `feat(db): add background_jobs outbox tables, claim functions and jobs permissions`.

### Task 3: Enqueue on move (transactional outbox)

**Files:**
- Create: `server/openflow/repositories/background_jobs.py`
- Create: `server/openflow/services/outbox.py`
- Modify: `server/openflow/repositories/transitions.py`
  (`insert_transition` returns `UUID` via `RETURNING id`)
- Modify: `server/openflow/services/moves.py` (`_apply_move` enqueues,
  and the audit `data` gains `"job_ids": [str, ...]`)
- Test: `server/tests/test_outbox.py`

**Interfaces:**
- Consumes: `find_stage` (moves.py), `OnEnterAction` (engine/definition.py).
- Produces:
  - `repositories.background_jobs.insert_job(session, *, org_id: UUID, kind: str, payload: dict[str, Any], idempotency_key: str, application_id: UUID | None, source_transition_id: UUID | None, delay: timedelta | None = None) -> UUID`.
    `run_at` is `now() + delay` in SQL.
  - `repositories.background_jobs.notify_new_jobs(session) -> None`
    (`SELECT pg_notify('openflow_jobs', '')`).
  - `services.outbox.enqueue_stage_actions(session, *, org_id: UUID, application_id: UUID, transition_id: UUID, stage: StageDefinition | None) -> list[UUID]`.
    It returns `[]` for None or empty `on_enter`, and notifies once when
    it inserted any jobs.
  - `services.outbox.idempotency_key(transition_id: UUID, action_index: int) -> str`.
  - `NOTIFY_CHANNEL = "openflow_jobs"` lives in `services/outbox.py`.

- [ ] **Step 1: Write failing tests** (they seed the DepEd pipeline through existing fixtures):
  - `test_move_to_stage_with_actions_enqueues_one_job_per_action`:
    a move into `initial_eval` makes one `send_email` job with
    `idempotency_key == f"{transition_id}:0"`, status `queued`,
    `application_id`, `source_transition_id`, and
    `payload["action"] == {"type": "send_email", "template": "acknowledgement"}`.
  - `test_move_to_stage_without_actions_enqueues_nothing`.
  - `test_failed_move_enqueues_nothing`: a gate failure or version
    conflict leaves zero rows.
  - `test_remind_after_days_sets_run_at_in_future`: build an in-memory
    `StageDefinition` with `remind_after_days(days=3)` and call
    `enqueue_stage_actions`. Assert `run_at - created_at` is between
    3 days and 3 days + 5 s.
  - `test_enqueue_notifies_channel`: a raw psycopg connection
    `LISTEN openflow_jobs`. After the move commits,
    `notifies(timeout=2)` yields one notify.
  - `test_move_audit_lists_job_ids`.
- [ ] **Step 2:** Run `uv run pytest tests/test_outbox.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement. `_apply_move` keeps the transition id and
  calls `enqueue_stage_actions` with
  `find_stage(loaded.definition, to_stage)`. Pass `loaded` into
  `_apply_move` instead of re-reading the version.
- [ ] **Step 4:** Run the full suite plus ruff and pyright. Expected: pass.
- [ ] **Step 5: Commit** `feat(engine): enqueue on_enter actions as background jobs in the move transaction`.

### Task 4: Worker core (claim, process, retry, dead letter)

**Files:**
- Create: `server/openflow/worker/__init__.py`
- Create: `server/openflow/worker/backoff.py`
- Create: `server/openflow/worker/handlers.py`
- Create: `server/openflow/worker/test_noop.py`
- Create: `server/openflow/worker/runner.py`
- Create: `server/openflow/repositories/job_claims.py` (definer calls,
  fenced updates, attempt inserts)
- Modify: `server/tests/test_error_guards.py`: include `openflow/worker/`
  in the walked packages.
- Test: `server/tests/worker/test_backoff.py`,
  `server/tests/worker/test_runner.py`

**Interfaces:**
- Consumes: `background_jobs_claim/extend_lease/release`,
  `AppError`/`CATALOG`, `set_org_context`, `log_app_error`,
  `to_app_error`-equivalent normalization.
  - Move `to_app_error` from `cli.py` into
    `core/errors.py` as `as_app_error(error: Exception) -> AppError`,
    and have the CLI import it. That way the logic isn't duplicated.
- Produces:
  - `backoff.backoff_seconds(attempts: int, rng: random.Random) -> float`.
  - `handlers.JobContext` (frozen dataclass): `job_id: UUID`,
    `org_id: UUID`, `kind: str`, `payload: Mapping[str, Any]`,
    `idempotency_key: str`, `attempt: int`.
  - `handlers.Handler = Callable[[AsyncSession, JobContext], Awaitable[None]]`.
  - `handlers.HANDLERS: Mapping[str, Handler]`, which in 3b is
    `{"test_noop": test_noop.run}`.
  - `test_noop.run(session, ctx)`:
    - with payload `{"sleep_ms": int}`, it awaits that long;
    - with `{"fail_code": str}`, it raises `AppError(CATALOG[code])`;
    - with `{"raise_unexpected": true}`, it raises `RuntimeError`;
    - when the env var `OPENFLOW_TEST_NOOP_SINK_URL` is set, it POSTs
      `{"job_id"}` there with the header `Idempotency-Key: <ctx.idempotency_key>`
      through `urllib.request` in `asyncio.to_thread` with a 5 s
      timeout. Any `OSError` or non-2xx becomes
      `dependency.test_sink_failed` (retryable).

    The URL comes from config only, never from the payload.
  - `runner.WorkerConfig` (frozen): `worker_id: str`, `concurrency: int = 4`,
    `lease: timedelta = 120 s`, `poll_seconds: float = 5.0`,
    `shutdown_grace_seconds: float = 30.0`.
  - `runner.Worker(session_factory, config, handlers=HANDLERS, rng=random.Random())`
    with these methods:
    - `async run_batch() -> int`: claim up to `concurrency`, process
      them concurrently, and return the number claimed;
    - `async drain() -> int`: run batches until one returns 0, and
      return the total;
    - `async process(job_id: UUID, org_id: UUID) -> None`;
    - `async renew_leases() -> None`.
- Processing algorithm (the part the signatures don't pin):
  1. Open one session transaction, `set_org_context(org_id)`, and load
     the job row with `WHERE id = :id AND status = 'running' AND locked_by = :me`.
     If there is no row, log `background_job.lease_lost` and return.
  2. Run the handler inside `session.begin_nested()`. On success, run a
     fenced `UPDATE ... SET status='succeeded', finished_at=now(), locked_by=NULL, locked_until=NULL, last_error=NULL WHERE id=:id AND status='running' AND locked_by=:me RETURNING id`.
     If no row comes back, raise `background_job.lease_lost` so the
     whole transaction rolls back. Then insert a `succeeded` attempt.
  3. On an exception, the savepoint rolls back.
     `err = as_app_error(exc)`, plus `log_app_error(err, job_id=..., org_id=...)`.
     - If `err.retryable and attempts < max_attempts`, the fenced update
       sets `queued`, `run_at = now() + make_interval(secs => backoff)`
       and `last_error` (the JSON shape from Global Constraints), and
       clears the lock.
     - Otherwise it sets `dead`, `finished_at = now()` and `last_error`.

     It inserts a `failed` attempt with the error JSON and commits.
  4. A lease-renewal task runs every `lease/3` while the batch is in
     flight and calls `extend_lease` for the in-flight ids.
  5. Claim errors from the DB (`OperationalError`/`InterfaceError`) are
     normalized and logged, and the loop sleeps `poll_seconds`. They
     never propagate out of `run_forever` (Task 5).

- [ ] **Step 1: Write failing tests:**
  - `test_backoff_bounds`: `attempts=1` gives [24, 36]; `attempts=3`
    gives [96, 144]; `attempts=12` gives [2880, 4320]. Check each across
    200 seeded draws.
  - `test_success_marks_succeeded_with_one_attempt_row`.
  - `test_retryable_error_requeues_with_backoff`:
    `fail_code="dependency.database_unavailable"` leaves status
    `queued`, `attempts == 1`, `run_at > now() + 20s`,
    `last_error.code == "dependency.database_unavailable"`, and
    `last_error.retryable is True`.
  - `test_non_retryable_error_goes_straight_to_dead`: `fail_code="move.gate_failed"`
    gives `dead` after 1 attempt.
  - `test_retryable_error_dead_after_max_attempts`: `max_attempts=2`.
    Force `run_at = now()` between batches; it ends `dead` with 2
    `failed` attempts.
  - `test_unexpected_exception_is_internal_unexpected_with_origin`:
    `last_error.origin.function` ends with `test_noop.run`, and the
    status is `dead`.
  - `test_unhandled_kind_is_never_claimed`: a `send_email` job stays
    `queued` after `drain()`.
  - `test_lease_lost_rolls_back`: between the claim and the fenced
    update, the owner sets `locked_by='other'`. The job is not
    `succeeded` by this worker, and no `succeeded` attempt row exists.
  - `test_expired_lease_is_reclaimed_with_lease_expired_attempt`:
    claim with worker "w1", let the owner set
    `locked_until = now() - 1s`, then `drain()` with "w2". The job is
    `succeeded`, and the attempts are `[lease_expired(1), succeeded(2)]`.
  - `test_expired_lease_at_max_attempts_goes_dead`.
  - `test_worker_acts_only_under_job_org`: org A and org B each get a
    `test_noop` job. A spy handler records
    `current_setting('app.org_id')` and the `count(*)` of
    `applications` visible. Each equals its own job's org.
  - `test_two_workers_never_run_same_job`: 40 jobs with `sleep_ms=20`,
    two `Worker` instances running `drain()` concurrently via
    `asyncio.gather`. Each job has exactly one `succeeded` attempt, and
    the total is 40.
  - `test_concurrent_claims_are_disjoint`: two app connections call
    `background_jobs_claim` at the same time. The returned id sets don't
    intersect.
  - `test_worker_survives_claim_database_error` (Review Focus 1):
    monkeypatch the claim repository function to raise
    `OperationalError` once. `run_batch` returns 0, logs
    `dependency.database_unavailable`, and the next `run_batch` claims
    normally.
- [ ] **Step 2:** Run `uv run pytest tests/worker -q`. Expected: FAIL.
- [ ] **Step 3:** Implement the modules above and move `to_app_error` →
  `core.errors.as_app_error`. The existing CLI tests must still pass.
- [ ] **Step 4:** Run the full suite plus ruff and pyright. Expected: pass,
  and the error guard test also walks `openflow/worker/`.
- [ ] **Step 5: Commit** `feat(worker): claim, process, backoff and dead-letter background jobs`.

### Task 5: `openflow worker` command, LISTEN/NOTIFY, shutdown and the kill-test

**Files:**
- Create: `server/openflow/worker/loop.py` (`run_forever`)
- Create: `server/openflow/__main__.py` (`from openflow.cli import app; app()`)
- Modify: `server/openflow/cli.py` (`worker` command)
- Test: `server/tests/worker/test_loop.py`,
  `server/tests/worker/test_kill.py`

**Interfaces:**
- Consumes: `Worker`, `WorkerConfig` (Task 4), `NOTIFY_CHANNEL` (Task 3).
- Produces:
  - `loop.run_forever(worker: Worker, listen_url: str, stop: asyncio.Event, health_file: Path | None, once: bool = False) -> None`:
    - LISTEN on a dedicated psycopg `AsyncConnection` (autocommit) at
      `listen_url`;
    - loop: `drain()`, touch `health_file`, then wait for a notify via
      `conn.notifies(timeout=poll_seconds, stop_after=1)` or for `stop`;
    - on a listener connection error: log
      `dependency.database_unavailable`, reconnect next iteration, and
      keep polling;
    - `once=True`: one `drain()`, then return.
  - On `stop`: stop claiming, wait up to `shutdown_grace_seconds` for
    the in-flight tasks, then cancel the rest and call
    `background_jobs_release` for their ids.
  - The CLI is `openflow worker [--concurrency 4] [--once] [--lease-seconds 120] [--poll-seconds 5] [--shutdown-grace-seconds 30] [--health-file PATH]`.
    - `DATABASE_URL` is read from the environment, else `config.missing_setting`.
    - `worker_id` is `f"{socket.gethostname()}:{os.getpid()}"`.
    - SIGTERM/SIGINT set `stop` via `loop.add_signal_handler`.
    - The listen URL is the SQLAlchemy URL with `drivername="postgresql"`
      (`make_url(...).set(...).render_as_string(hide_password=False)`).
      It is never logged.

- [ ] **Step 1: Write failing tests:**
  - `test_notify_wakes_worker_quickly`: start `run_forever` with
    `poll_seconds=30`, enqueue a job plus notify. It is `succeeded`
    within 3 s.
  - `test_poll_fallback_runs_due_job_without_notify` (Review Focus 2):
    use `poll_seconds=0.5` and insert a job through the owner with no
    NOTIFY. It is `succeeded` within 3 s.
  - `test_once_drains_and_exits`.
  - `test_health_file_touched_each_iteration`.
  - `test_sigterm_finishes_in_flight_job` (Review Focus 5): run the
    subprocess worker with a `sleep_ms=1500` job and send SIGTERM after
    the claim. The exit code is 0, the job is `succeeded`, and there is
    1 attempt row.
  - `test_shutdown_grace_releases_job`: `sleep_ms=10000` with
    `--shutdown-grace-seconds 0.5` and SIGTERM. The job ends `queued`,
    `attempts == 0`, and a `released` attempt row exists.
  - `test_kill_mid_batch_loses_nothing_and_duplicates_nothing`
    (the spec's kill-test):
    1. Start a `ThreadingHTTPServer` sink on 127.0.0.1 with an ephemeral
       port. It records every request's `Idempotency-Key` in
       `received: list[str]`, applies each key at most once into
       `applied: set[str]`, and returns 200.
    2. Enqueue N=30 `test_noop` jobs with `sleep_ms=200` for org A.
    3. Start worker 1 as a subprocess: `sys.executable -m openflow worker --concurrency 4 --lease-seconds 2 --poll-seconds 0.2`,
       with env `DATABASE_URL=TEST_DATABASE_URL` and
       `OPENFLOW_TEST_NOOP_SINK_URL`. Only the needed variables are
       passed, plus `PATH`.
    4. Poll until `len(set(received)) >= 6`, then `SIGKILL` and `wait()`.
    5. Assert that at least one job is still `running`. That proves the
       kill landed mid-batch.
    6. Sleep 2.5 s (the lease expires), then run worker 2 with `--once`
       to completion (timeout 60 s).
    7. Assert:
       - all 30 jobs are `succeeded`, and none are `running` or `queued`;
       - `applied` equals the set of the 30 idempotency keys;
       - each job has exactly one `succeeded` attempt row;
       - at least one `lease_expired` attempt row exists.

       Print `len(received) - 30` (duplicate deliveries the sink
       deduplicated) for the record. Don't assert it.

    The fixture aborts if `TEST_DATABASE_URL` doesn't point at
    `openflow_test` (reuse `require_test_database`), and the subprocess
    never receives `DATABASE_URL` from the outer environment.
- [ ] **Step 2:** Run `uv run pytest tests/worker -q`. Expected: FAIL.
- [ ] **Step 3:** Implement `loop.py`, the CLI command and `__main__.py`.
- [ ] **Step 4:** Run the kill-test 5 times in a row:
  `for i in 1 2 3 4 5; do uv run pytest tests/worker/test_kill.py -q || break; done`.
  Expected: 5 passes (no flake). Then run the full suite, ruff and pyright.
- [ ] **Step 5: Commit** `feat(worker): add openflow worker command with listen/notify, graceful shutdown and kill-test`.

### Task 6: Ops API (`/api/jobs-queue`)

**Files:**
- Create: `server/openflow/api/routers/jobs_queue.py`
- Create: `server/openflow/services/jobs_queue.py`
- Create: `server/openflow/schemas/jobs_queue.py`
- Modify: `server/openflow/repositories/background_jobs.py` (list,
  counts, get, attempts, retry)
- Modify: `server/openflow/main.py` (include the router)
- Modify: `server/tests/test_route_coverage.py` (the known routes)
- Test: `server/tests/test_jobs_queue.py`

**Interfaces:**
- Produces (schemas):
  - `JobErrorOut`: `code`, `kind`, `retryable`, `message`, `details`,
    `origin: {module, function}`.
  - `JobOut`: `id`, `kind`, `status`, `attempts`, `max_attempts`,
    `run_at`, `locked_until`, `application_id`, `source_transition_id`,
    `last_error: JobErrorOut | None`, `created_at`, `updated_at`,
    `finished_at`.
  - `JobAttemptOut`: `attempt`, `started_at`, `finished_at`, `outcome`,
    `error`, `worker_id`.
  - `JobListOut`: `items: list[JobOut]`, `next_before: UUID | None`,
    `counts: dict[str, int]` (every status key, including zeros).
  - `JobDetailOut`: `job: JobOut`, `attempts: list[JobAttemptOut]`
    (oldest first).
- Routes:
  - `GET /api/jobs-queue` with `require("jobs.view")`. Query: `status`,
    `kind`, `code` (`last_error->>'code'`), `application_id`,
    `created_from`, `created_to`, `before` (keyset on `id` desc), and
    `limit` (1–200, default 50).
  - `GET /api/jobs-queue/{job_id}` with `require("jobs.view")`.
  - `POST /api/jobs-queue/{job_id}/retry` with `require("jobs.retry")`.
    - It runs one conditional
      `UPDATE ... WHERE id=:id AND status='dead' RETURNING`.
    - If no row comes back, a visible job raises
      `background_job.not_dead` (409) and a missing or other-org job
      raises `resource.not_found`.
    - Then it calls `audit.record(action="background_job.retry", entity_type="background_job", data={"max_attempts": new})`
      and `notify_new_jobs`, and returns `JobOut`.
  - Every route uses `DbSession`.
  - Unknown `status`/`kind` filter values return 422 through the usual
    validation (`Literal` types).

- [ ] **Step 1: Write failing tests:**
  - `test_list_counts_and_filters`: seed jobs in several statuses and
    kinds. `counts` matches, and each filter narrows correctly. Paging
    with `before` returns disjoint pages that cover all rows.
  - `test_detail_includes_attempts_and_last_error_fields`.
  - `test_retry_dead_job_requeues_and_audits`: the status is `queued`,
    `max_attempts == old + 3`, `run_at <= now()`, and an audit row with
    `background_job.retry` exists.
  - `test_retry_twice_second_is_conflict` (Review Focus 3): fire two
    concurrent retries via `asyncio.gather`. One returns 200 and one
    409 `background_job.not_dead`. `max_attempts == old + 3`.
  - `test_retry_non_dead_is_conflict`.
  - `test_other_org_job_is_404_for_detail_and_retry` (Review Focus 4).
  - `test_org_a_list_never_shows_org_b_jobs`.
  - `test_recruiter_and_viewer_get_403`, and
    `test_hr_admin_can_view_and_retry`.
- [ ] **Step 2:** Run `uv run pytest tests/test_jobs_queue.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement routers → services → repositories, and add
  the three paths to the route coverage test's known list.
- [ ] **Step 4:** Run the full suite plus ruff and pyright. Expected: pass.
- [ ] **Step 5: Commit** `feat(api): add jobs-queue ops endpoints with retry`.

### Task 7: Operations page (web)

**Files:**
- Create: `web/src/features/operations/queries.ts`
- Create: `web/src/features/operations/OperationsPage.tsx`
- Create: `web/src/features/operations/OperationsPage.test.tsx`
- Modify: `web/src/routes/router.tsx` (add `operations`)
- Modify: `web/src/routes/AppShell.tsx` (a nav with links to Jobs and
  Operations; Operations shows only when `me.permissions["jobs.view"]`)
- Modify: `web/src/lib/errorCodes.ts` (add `background_job.not_dead`)

**Interfaces:**
- Consumes: Task 6 JSON shapes, mirrored as TypeScript interfaces with a
  comment pointing at `server/openflow/schemas/jobs_queue.py`.
- Produces:
  - `useJobsQueue(filters)` with key `["jobs-queue", filters]`,
    refetching every 10 s;
  - `useJobDetail(id, enabled)`;
  - `useRetryJob()`, which invalidates `["jobs-queue"]` on success.

- [ ] **Step 1: Write failing tests** (Vitest + Testing Library, with
  mocked fetch like `JobsPage.test.tsx`):
  - `renders status counts and job rows`: the kind, application link,
    status, attempts, last error code with its origin module and
    function, and next run;
  - `expanding a row shows attempt history`;
  - `retry button only on dead rows and only with jobs.retry`;
  - `retry posts and refreshes the list`;
  - `shows the not_dead conflict message`;
  - `Operations nav link hidden without jobs.view`.
- [ ] **Step 2:** Run `nix develop -c bash -c 'cd web && npm test -- --run'`. Expected: FAIL.
- [ ] **Step 3:** Implement with the existing Tailwind table style and the
  status filter as a `<select>`. `QueryStatus` handles loading and
  errors.
- [ ] **Step 4:** Run `npm test -- --run`, `npx tsc --noEmit` and
  `npx eslint .`. Expected: all pass, with 0 errors.
- [ ] **Step 5: Commit** `feat(web): add operations page for background jobs`.

### Task 8: Run, deploy and docs

**Files:**
- Modify: `process-compose.yaml`: add a `worker` process,
  `cd server && uv run openflow worker --health-file ../.worker-health`,
  depending on `migrate` completing.
  - Readiness probe: `find ../.worker-health -newermt '-30 seconds' | grep -q .`
    (run from `server/`), with `availability.restart: on_failure`.
- Modify: `process-compose.demo.yaml`: the same, with
  `openflow worker --health-file ./.demo-data/worker-health`, depending
  on `seed`.
- Modify: `deploy/compose.yaml`: add a `worker` service with the same
  image and `entrypoint: ["openflow", "worker"]`.
  - Its `environment:` list holds only `DATABASE_URL` and `LOG_LEVEL`,
    each with `${VAR:?}`.
  - `depends_on: server: condition: service_healthy`, so migrations
    have run.
  - Its healthcheck is the python one-liner checking the health file's
    mtime, with `--health-file /tmp/worker-health`.
- Modify: `.gitignore` (`.worker-health`)
- Modify: `README.md`: a worker section covering the command and flags,
  where to see jobs, and that the action kinds run as their slices land.
- Create: `docs/decisions/0010-outbox-and-worker.md`. It covers the
  outbox, definer claim plus fence, lease and renewal, backoff, the
  idempotency key, the kill-test, why not procrastinate or Celery, the
  `background_jobs` naming, the "unhandled kinds stay queued" rule, and
  the audit exception (the attempts table is the worker trail). It ends
  with `## AI Assistance` and both boxes.
- Modify: `CLAUDE.md`: in the backend rules' audit exceptions, add
  "worker job status changes (trail in `background_job_attempts`; see
  ADR 0010)".
- Modify: `AI_DISCLOSURE.md`: this session's row (date 2026-12-08, the
  link, the work).

- [ ] **Step 1:** Run `nix develop -c process-compose -f process-compose.yaml config`
  or the equivalent validation, and `podman-compose -f deploy/compose.yaml config`
  via `distrobox-host-exec ... nix run nixpkgs#podman-compose -- ... config`.
  Expected: both parse.
- [ ] **Step 2:** Run `nix flake check`. Expected: pass.
- [ ] **Step 3: Manual check** in `nix run .#dev`:
  - move a DepEd applicant to `initial_eval`;
  - the Operations page shows a `queued` `send_email` job (no handler
    until 3c);
  - an owner-inserted `test_noop` job turns `succeeded`;
  - the worker shows healthy in the process-compose TUI.

  Take a screenshot of the Operations page and save it to
  `docs/screenshots/phase-3b-operations.png`.
- [ ] **Step 4: Commit** `chore: run the worker in dev, demo and compose; add adr 0010`.

---

## Final verification (before the PR)

- `cd server && uv run pytest -q` (all pass, including `tests/worker/test_kill.py`),
  `uv run ruff check`, `uv run pyright`.
- `cd web && npm test -- --run && npx tsc --noEmit && npx eslint .`.
- `nix flake check`.
- The `spec-reviewer` subagent on the branch diff against this plan and
  the spec's 3b sections.
