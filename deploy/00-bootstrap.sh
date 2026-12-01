#!/bin/sh
# Postgres image init hook: apply the shared bootstrap.sql with passwords from the environment.
set -eu

# Fail fast when a password is missing (set -u aborts on unset, this also rejects empty)
: "${OPENFLOW_OWNER_PASSWORD:?OPENFLOW_OWNER_PASSWORD is required}"
: "${OPENFLOW_APP_PASSWORD:?OPENFLOW_APP_PASSWORD is required}"

# bootstrap.sql lives outside /docker-entrypoint-initdb.d so the image does not run it unparameterized
exec psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" --dbname postgres \
    -v owner_password="$OPENFLOW_OWNER_PASSWORD" \
    -v app_password="$OPENFLOW_APP_PASSWORD" \
    -f /openflow/bootstrap.sql
