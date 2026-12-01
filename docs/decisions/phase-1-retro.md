# Phase 1 retro (foundation)

Date: 2026-12-01
Scope: Tasks 1-8 on `feat/phase-1-foundation` (dev shell, FastAPI skeleton,
RLS schema, auth/RBAC core, CLI, auth routes, React shell, packaging).

## What worked

- Pre-flight scan of the plan before dispatching found real defects
  (definer functions under FORCE RLS, `CREATE DATABASE` inside DO blocks,
  foreground Postgres for process-compose, `orgs` has no `org_id`,
  dependency rule for permissions without `.view`) and turned each into a
  ruling before any code existed.
- One implementer plus an independent reviewer per task. Reviews found
  every Important issue below; none reached a later task.
- Tests that assert structure rather than behaviour only: RLS tables
  discovered from `pg_policies` must equal the expected list, a route
  coverage test requires a permission or public marker, and a guard test
  pins `DbSession` usage.
- The shared `db/bootstrap.sql` serves the dev shell and compose, so the
  role model is exercised in both.
- uv2nix needed no overrides; no Dockerfile fallback was needed.

## What surprised us

- FORCE RLS applies to the table owner, which broke the planned
  owner-owned SECURITY DEFINER functions (ADR 0004).
- A pooled connection reads `''` (not NULL) from `current_setting` after a
  transaction-local `set_config`, so `''::uuid` errors instead of failing
  closed.
- FK constraint checks bypass RLS, so cross-org references were possible
  with plain foreign keys.
- FastAPI's default dependency scope commits after the response is sent.
- initdb inherited the host locale unless encoding and locale were pinned.
- Starlette answers 405 for non-GET unknown `/api` paths unless an explicit
  catch-all is added.

## LLM errors caught

| Error | Caught by | Fix |
|---|---|---|
| Commit ran after the response was sent (default request scope on the session dependency) | Task 2 review | `DbSession` with `scope="function"` plus guard test (ADR 0002) |
| No `X-Request-ID` on 500 responses and validation errors; client-supplied ID not validated | Task 2 review | Request ID set in the error handlers; incoming value validated |
| `ALLOWED_ORIGINS` had a default, so the CSRF check could fail open | Task 2 review | Variable is required at startup |
| initdb locale/encoding not pinned (host locale leaked in) | Task 1 review | UTF8 with builtin `C.UTF-8`, cluster recreated and verified |
| Owner-owned SECURITY DEFINER functions see no rows under FORCE RLS | Pre-flight scan, before Task 3 | `openflow_auth` BYPASSRLS role (R7, ADR 0004) |
| Policy cast `''::uuid` errors on pooled connections | Task 3 implementer, test | `NULLIF(...)` in the policy |
| Cross-org references allowed by plain FKs | Task 3 review | Composite `(org_id, x_id)` FKs |
| Login rate limiter was check-then-act across awaits, so a concurrent burst bypassed it | Task 6 review | Atomic `try_acquire` plus concurrency test |
| Compose passed the Postgres superuser password to the server via a shared env file | Task 8 review | Explicit per-service environment |
| Non-GET to unknown `/api` paths returned 405 instead of 404 | Task 8 review | All-methods `/api` 404 route preserving real 405s |

## Follow-ups

Security and deployment
- Separate migrate job so the server no longer holds owner credentials
  (ADR 0005); consider migration locking for multiple replicas.
- Rate limiter: per-process only; single shared IP key behind a proxy or
  NAT is a lockout lever. Document in deploy docs; add a trusted-proxy
  option or shared store. Also O(n) sweep above 10k keys and unbounded keys
  within the window.
- Login does not revoke a presented stale session; WebSocket scopes bypass
  the Origin check (relevant once WebSockets exist).
- Superuser password `dev` reachable on 127.0.0.1 in dev; note in CLAUDE.md.

Backend
- `last_seen_at` is updated on every request (row lock); throttle it.
- Argon2 hashing in `create_org` runs on the event loop inside a savepoint.
- `core/audit` imports repositories (upward dependency); `services/orgs.py`
  reads psycopg `diag.constraint_name` (driver detail in a service).
- CLI catches only `AppError`; a DB outage prints a traceback.
- Minimal email validation and no maximum lengths on inputs.
- A failed login attempt is consumed even on non-credential failures (DB
  error).
- Unhandled exceptions are logged twice (handler and uvicorn).

Test gaps
- No cross-org insert/update test for `orgs`; DML tests cover only
  `roles`/`role_grants`; no model-vs-migration drift check; `migrated_db`
  only upgrades, so a stale schema at the same revision is not rebuilt.
- No positive `audit_log` NULL-actor test; invariant tests run as owner,
  not as the app role.
- Missing: multi-role merge end to end, exhaustive R5 dependency rule,
  negative case for the scope guard, principal resolved once per request.
- `route_has_marker` accepts a marker anywhere in the tree and does not
  require exactly one.
- Autouse truncate fixture forces a live DB for pure unit tests; guard
  checks the URL database name, not `current_database()`.

Frontend
- Logout returning 401 (expired session) leaves the user stuck with cached
  `me`; treat as success. Add a global 401 handler.
- Match 429 by status as well as code.
- Field errors lack `id` and `aria-describedby`.
- `nextPath` guard does not reject control characters.

Dev environment and packaging
- `dev-db.sh`: pwfile not removed if initdb fails; unquoted `$PGDATA` in the
  `pg_ctl -o` string; `PGDATA` depends on the directory `nix develop` was
  entered from; foreground mode does not check for a running background
  server.
- `LD_LIBRARY_PATH` exported shell-wide for the greenlet wheel.
- process-compose: `api` has no readiness probe; `web` runs `npm install`
  on every start.
- `C.UTF-8` gives codepoint ordering, not linguistic.
- 405 preservation relies on Starlette route internals; `OPENFLOW_VERSION`
  is not checked against `pyproject.toml`.

Phase 2 carry-overs
- Every org-scoped child table uses composite `(org_id, x_id)` FKs.
- Several comment-rule gaps remain (uncommented conditionals in
  `logging.py`, `errors.py`, `dev-db.sh`, a test loop).
