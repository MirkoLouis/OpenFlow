# 0005. Single server image built with uv2nix and dockerTools

Date: 2026-12-01
Status: Accepted

## Context

Deployment should be one image plus Postgres, reproducible from the repo,
with no Dockerfile drift from the Nix dev shell.

## Decision

- `nix/packaging.nix` builds the Python environment with uv2nix (from
  `uv.lock`) and a layered image with `dockerTools`; it runs as a non-root
  user. uv2nix needed no overrides.
- One process serves both the API and the built SPA: FastAPI mounts the web
  `dist` directory (`WEB_DIST_DIR`). Static file paths are resolved and
  checked to stay inside the dist directory (traversal, symlink, absolute
  and over-long path tests). Unknown `/api/*` paths return 404 JSON, never
  the SPA fallback.
- The entrypoint (`deploy/entrypoint.sh`) runs `alembic upgrade head` and
  then `uvicorn openflow.main:create_app --factory`.
- `deploy/compose.yaml` runs the server and `postgres:18`, initialised with
  the shared `db/bootstrap.sql`. The server gets an explicit environment
  (not a shared env file), so the Postgres superuser password never
  reaches it.
- No Dockerfile. Falling back to one would have required asking first.

## Alternatives

- Dockerfile with pip/uv: rejected; second source of truth for versions.
- Separate nginx container for the SPA: rejected; more moving parts for a
  small app.
- `buildLayeredImage` vs `streamLayeredImage`: layered build is sufficient.

## Consequences

- Migrate-at-start means the server environment contains
  `MIGRATION_DATABASE_URL` (owner credentials) next to the app
  credentials. Follow-up: a separate one-shot migrate job so the long
  running server holds only `openflow_app`.
- Migrations run on every container start, so concurrent replica starts
  would all attempt them (no explicit locking was added). Single-replica
  deployment is assumed until the migrate job exists.
- Building the image requires Nix; contributors without it cannot rebuild
  locally.
