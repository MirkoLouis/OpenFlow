# OpenFlow

FastAPI + Postgres 18 + React applicant tracking system (ATS).

## Commands

All tooling runs inside the Nix dev shell: prefix with `nix develop -c`.

- `scripts/dev-db.sh start|stop|status` manages the project-local Postgres in `./.pgdata` (127.0.0.1:54329, socket in `./.pgdata`). `start` also applies `db/bootstrap.sql`.
- `process-compose up` runs db, db-bootstrap, migrate, api, web (migrate/api/web are enabled as their tasks land).
- Server (`server/`): `uv run pytest`, `uv run ruff check`, `uv run pyright`, `uv run alembic upgrade head`.
- Web (`web/`): `npm run dev`, `npm test`.

## Layout

- `flake.nix` dev shell (python 3.14, uv, node 22, postgres 18, process-compose, ruff, pyright)
- `db/bootstrap.sql` idempotent roles/databases/extensions
- `scripts/` dev helpers; `server/` FastAPI app (routers -> services -> repositories); `web/` React app; `docs/` blueprint, design, plans

## Database and RLS rules

- Never use apt Postgres or `~/<db>-data`; only the project-local `./.pgdata` via `scripts/dev-db.sh`.
- Two roles: `openflow_owner` (owns DBs, runs migrations) and `openflow_app` (runtime, NOBYPASSRLS, never owns tables). Never run the app as the owner or a superuser.
- Every org-scoped table has `org_id uuid NOT NULL REFERENCES orgs(id)`, RLS `ENABLE` + `FORCE`, policy `org_isolation` using `current_setting('app.org_id', true)::uuid` for USING and WITH CHECK. Index every FK.
- Primary keys `uuid DEFAULT uuidv7()`, `timestamptz` UTC, `text` not `varchar`, no ENUM types (use `CHECK`).
- Parameterized SQL only.

## Conventions

- 4-space indent, short comment on every function/loop/conditional, early returns, no duplicated logic.
- Cross-cutting concerns (errors, logging, audit, db, security) live in `core/`.
- Error shape: `{"error": {"code", "message", "details"}}`.
- Branch + PR workflow, Conventional Commits; never push or commit to main without explicit approval.
