#!/usr/bin/env bash
# Container entrypoint: migrate the database, then serve API and SPA on :8080.
set -euo pipefail

# Apply pending migrations as the owner role (MIGRATION_DATABASE_URL is read by alembic/env.py)
alembic -c alembic.ini upgrade head

# Settings are read from the environment when the factory runs, not at import time
exec uvicorn openflow.main:create_app --factory --host 0.0.0.0 --port 8080
