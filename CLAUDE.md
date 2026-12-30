# OpenFlow

FastAPI + Postgres 18 + React applicant tracking system (ATS).

## Commands

All tooling runs inside the Nix dev shell: prefix with `nix develop -c`.

- `scripts/dev-db.sh start|stop|status` manages the project-local Postgres in `./.pgdata` (127.0.0.1:54329, socket in `./.pgdata`). `start` also applies `db/bootstrap.sql`.
- `nix run .#dev` (change the code, hot reload) and `nix run .#demo` (learn the app: built app on :8080 with the guided tour, which `DEMO_TOUR=true` turns on) are the supported launchers: they export the app environment (`FILE_STORAGE_DIR`, `EMAIL_*`/`SMTP_*`) and run process-compose (db, db-bootstrap, migrate, seed, api, worker, web, mailpit). A bare `nix develop -c process-compose up` lacks that environment, so the api and worker exit with `config.missing_setting`.
- Server (`server/`): `uv run pytest`, `uv run ruff check`, `uv run pyright`, `uv run alembic upgrade head`.
- Web (`web/`): `npm run dev`, `npm test`.

## Layout

- `flake.nix` dev shell (python 3.14, uv, node 22, postgres 18, process-compose, ruff, pyright, LibreOffice + DejaVu fonts for PDF conversion)
- `db/bootstrap.sql` idempotent roles/databases/extensions
- `scripts/` dev helpers; `server/` FastAPI app (routers -> services -> repositories); `web/` React app; `docs/` blueprint, design, plans

## Database and RLS rules

- Never use apt Postgres or `~/<db>-data`; only the project-local `./.pgdata` via `scripts/dev-db.sh`.
- Roles: `openflow_owner` (owns DBs, runs migrations), `openflow_app` (runtime, NOBYPASSRLS, never owns tables) and `openflow_auth` (NOLOGIN BYPASSRLS, owns only the SECURITY DEFINER auth functions). Never run the app as the owner or a superuser.
- FORCE RLS applies to the table owner too: a SECURITY DEFINER function that must see rows across orgs is owned by `openflow_auth`, never `openflow_owner`, with `SET search_path = public, pg_temp` and schema-qualified tables.
- Every org-scoped table has `org_id uuid NOT NULL REFERENCES orgs(id)`, RLS `ENABLE` + `FORCE`, policy `org_isolation` using `NULLIF(current_setting('app.org_id', true), '')::uuid` for USING and WITH CHECK. Index every FK.
- FK checks bypass RLS: every reference from an org-scoped table to another org-scoped table is a composite FK `(org_id, x_id) REFERENCES x(org_id, id)` (the parent has `UNIQUE (org_id, id)`). Add a cross-org insert test per new FK.
- Every new org-scoped table needs an entry in `tests/test_rls.py` (`ORG_SCOPED_TABLES`, `INSERT_FOR_OTHER_ORG`); the tests fail if the map and the DB disagree.
- Primary keys `uuid DEFAULT uuidv7()`, `timestamptz` UTC, `text` not `varchar`, no ENUM types (use `CHECK`).
- Parameterized SQL only.

## Backend rules

- Inject the DB session only via `core.db.DbSession` (`Depends(get_session, scope="function")`); a bare `Depends(get_session)` commits after the response is sent. `tests/test_route_coverage.py` enforces it.
- Every route declares `require("<key>")`, `authenticated()` or `public_route()`. The coverage test expands routers with `fastapi.routing.iter_route_contexts` (FastAPI 0.165 stores included routers lazily in `app.routes`); keep it asserting that known `/api` routes are discovered.
- An admin's change to an existing user starts with `start_user_change` (a new user with `start_change`) in `services/user_changes.py`.
- Lock order: organization, user, MFA credential, login challenge, sessions. The account page already holds its session row before the credential, so a change that ends sessions must not lock the credential. Resetting MFA needs both: `remove_mfa` (`services/mfa.py`) deletes the sessions, then locks the credential, then deletes the sessions again. A user's second session can still deadlock with it (retryable 503).
- Never lock a user (or org) row `FOR UPDATE`, only `FOR NO KEY UPDATE`: inserts that refer to it take `KEY SHARE`, so a sign-in could deadlock. Postgres still takes `FOR UPDATE` for an UPDATE that changes a column with a unique index, such as `username`.
- Check-then-act on shared in-process state (rate limiter, caches) must not await between the check and the update.
- Every service write records `core.audit.record` in the same transaction (exceptions: `sessions.last_seen_at` heartbeat, failed logins; login challenges; worker job status changes, whose trail is `background_job_attempts`; see ADR 0004, ADR 0010 and ADR 0015).
- A new permission that changes access, exports data or is as sensitive goes into `MFA_REQUIRED_PERMISSIONS` (`core/mfa_policy.py`).
- Whether a user needs MFA is asked only through `Principal.requires_mfa()` or `requires_mfa(policy, grants)`, never from the permissions alone: `users.mfa_policy` can decide otherwise.
- `get_session` rolls back when a route raises. A route that must keep what it wrote although it answers with an error (wrong-code count) returns `respond(request.scope, error)` instead.
- Validation errors carry only `loc` and `type`, never the submitted value.
- When a change ends or alters access, test the affected user's open page too, both idle and on the next click.
- Compose services get explicit `environment:` lists (`${VAR:?}`), never a shared `env_file` carrying other services' secrets.

## Conventions

- 4-space indent, short comment on every function/loop/conditional, early returns, no duplicated logic.
- Cross-cutting concerns (errors, logging, audit, db, security) live in `core/`.
- Error shape: `{"error": {"code", "message", "details"}}`.
- Branch + PR workflow, Conventional Commits; never push or commit to main without explicit approval.

## Pull requests

- Commits carry only `Co-Authored-By`, with no session link. Each agent session adds one row (date, link, work) to the "Agent sessions" table in `AI_DISCLOSURE.md`.
- Every PR description has the `## AI Disclosure` section from `.github/pull_request_template.md`. Tick the first box; leave the review box for the repository owner. The note says how AI was used and links `AI_DISCLOSURE.md`.
- New ADRs and design docs end with an `## AI Assistance` section with these boxes:
  - `- [x] AI was used to draft parts of this proposal.`
  - `- [ ] I validated assumptions, tradeoffs, and final recommendations.` (the owner ticks this one)
