# 0010. Transactional outbox in Postgres with a leased, fenced worker

Date: 2026-12-08
Status: Accepted

## Context

Phase 3 runs side effects (email, documents, notifications, reminders)
when an application enters a stage. A move must never fail or block
because of an action, and an action must not be lost or run twice if the
process dies. The queue also has to respect forced RLS (ADR 0004) and
the error taxonomy (ADR 0009).

## Decision

- **Outbox.** `background_jobs` is an org-scoped table under forced RLS.
  A job is inserted in the same transaction as the move that causes it,
  so the job exists if and only if the move committed. Idempotency is
  `UNIQUE (org_id, idempotency_key)`. `background_job_attempts` is an
  append-only log with one row per attempt outcome (`succeeded`,
  `failed`, `lease_expired`, `released`). Migration 0003 creates both.
- **Naming.** `background_jobs`, not `jobs`, because `jobs` already holds
  job postings.
- **Definer claim.** The worker claims across orgs, so claiming runs in
  `background_jobs_claim(worker, kinds, limit, lease)`, a SECURITY
  DEFINER function owned by `openflow_auth` (BYPASSRLS) with a pinned
  `search_path`. It picks due rows with `FOR UPDATE SKIP LOCKED`:
  `queued` with `run_at <= now()`, or `running` with an expired lease and
  attempts left. It sets `running`, `locked_by`, `locked_until` and
  `attempts = attempts + 1`, and returns `(id, org_id)`. Each expired
  lease it takes over gets a `lease_expired` attempt row. Jobs that
  expired with `attempts >= max_attempts` are buried first: status `dead`
  with `last_error` code `background_job.lease_expired`, plus an attempt
  row. The worker then processes each job in its own transaction with
  `app.org_id` set to the job's org.
- **Unhandled kinds stay queued.** The claim is filtered by the kinds the
  worker has handlers for, so a job whose handler is not shipped yet
  (`send_email` before 3c) waits instead of failing or dead-lettering.
- **Fence.** Every outcome write (`succeeded`, requeue, `dead`) has
  `WHERE status = 'running' AND locked_by = <worker> AND attempts =
  <claimed attempts>`. If it matches no row, another worker took the job
  over; the worker raises `background_job.lease_lost`, which rolls back
  the whole attempt, including the handler's writes, and logs it.
- **Lease and renewal.** The default lease is 120 s. While a batch runs,
  a renewal task calls `background_jobs_extend_lease` every lease/3 for
  the in-flight ids (fenced on `running` and `locked_by`).
- **Backoff.** A retryable error with `attempts < max_attempts` (default
  6) requeues with `run_at = now() + min(30 s * 2^(n-1), 1 h)` with
  +-20% uniform jitter; anything else is `dead`.
- **Wake-up.** Enqueue runs `NOTIFY openflow_jobs`; the worker `LISTEN`s
  and also polls every `--poll-seconds` (5) as a fallback.
- **Shutdown.** On SIGTERM the worker stops claiming and gives in-flight
  jobs `--shutdown-grace-seconds` (30). Jobs still running are cancelled
  and returned with `background_jobs_release`, which sets them `queued`,
  decrements `attempts` (a shutdown is not a failed try) and writes a
  `released` attempt row. After SIGKILL the lease expiry recovers them.
- **Health file.** A heartbeat task refreshes `--health-file` every 5 s
  for the life of the loop, so it means "process and event loop alive".
  It stays fresh during a database outage by design; database trouble
  shows as `dependency.database_unavailable` logs.
- **Effects.** Internal effects (documents, notifications) are written in
  the job's transaction and are exactly-once. External effects (email)
  are effectively-once: the job's idempotency key is sent as the
  `Idempotency-Key` to the provider.
- **Kill-test** (`tests/worker/test_kill.py`). 30 `test_noop` jobs each
  sleep, then POST to a test-only HTTP sink
  (`OPENFLOW_TEST_NOOP_SINK_URL`) with the job's `Idempotency-Key`. A
  worker subprocess (lease 2 s) is SIGKILLed once 6 distinct keys have
  arrived, and the test asserts that a job is still `running`. After the
  leases expire a second worker runs with `--once`. Assertions: all 30
  jobs `succeeded`; the sink applied each key exactly once (it
  deduplicates by key, and redeliveries after the kill are counted and
  printed); exactly one `succeeded` attempt per job; at least one
  `lease_expired` attempt. 3c reuses the harness for email.
- **Audit exception.** Worker status changes are not written to
  `audit_log`; `background_job_attempts` is their append-only trail, and
  the move's own audit row lists the enqueued job ids. The operator retry
  of a dead job is a user action and records `background_job.retry`.
  This sits next to ADR 0004's audit exceptions in the CLAUDE.md backend
  rules.
- **Migration detail.** The grants backfill (`jobs.view`, `jobs.retry`
  for existing owner and hr_admin roles) must see every org's rows, but
  `roles` and `role_grants` are FORCE RLS. Migration 0003 runs
  `NO FORCE ROW LEVEL SECURITY` on both tables, executes the backfill and
  re-forces them. DDL is transactional, so the tables are never left
  unforced after the migration commits or fails.

## Alternatives considered

- **procrastinate (a Postgres queue library).** It has the mechanics
  built in, but its tables and workers ignore our forced RLS and per-org
  context and know nothing of the taxonomy; we would spend the effort
  adapting around it.
- **Celery with Redis.** It adds an always-on service for self-hosters
  and cannot enqueue inside the move transaction.
- The chosen hand-built outbox costs a few hundred lines but keeps full
  control of RLS, leases, idempotency and taxonomy-driven retries.

## Consequences

- Delivery is at-least-once with fencing; exactly-once effects need an
  idempotent sink (key) or the same transaction.
- A new job kind needs a handler registered in `worker/handlers.py` and
  an entry in the `kind` CHECK constraint.
- The claim function and the worker share the lease semantics; changing
  one means changing both and the kill-test.
- A crashed job costs up to one lease (120 s) of latency before another
  worker retries it.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
