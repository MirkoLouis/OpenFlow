#!/usr/bin/env bash
# Manage the project-local Postgres in ./.pgdata (never apt Postgres).
# Usage: scripts/dev-db.sh start|stop|status|foreground|bootstrap
set -euo pipefail

# Resolve repo root and fixed settings
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PGDATA="${PGDATA:-$ROOT/.pgdata}"
PGPORT="${PGPORT:-54329}"
PGSUPERPASS="${PGSUPERPASS:-dev}"
export PGDATA PGPORT

# Create the cluster if it does not exist yet
init_cluster() {
    if [ -f "$PGDATA/PG_VERSION" ]; then
        return 0
    fi
    # Initialize beside the target and move into place, so PG_VERSION only exists for a complete
    # cluster (an interrupted initdb leaves only the stale $PGDATA.init, removed on the next run)
    rm -rf "$PGDATA.init"
    # Global so the EXIT trap can still see it; removed even when initdb fails (set -e).
    PWFILE="$(mktemp)"
    trap 'rm -f "$PWFILE"' EXIT
    printf '%s' "$PGSUPERPASS" >"$PWFILE"
    # Pin UTF8 + C.UTF-8 (builtin provider) so the cluster never depends on host LANG
    initdb -D "$PGDATA.init" --username=postgres --auth=scram-sha-256 --pwfile="$PWFILE" \
        -E UTF8 --locale=C.UTF-8 --locale-provider=builtin --builtin-locale=C.UTF-8 >/dev/null
    # -T: never nest inside an existing directory; fails if $PGDATA is a non-empty leftover
    mv -T "$PGDATA.init" "$PGDATA"
    # Clear now as well: db_foreground replaces the shell with exec, so EXIT would not fire.
    rm -f "$PWFILE"
}

# Apply the idempotent bootstrap as the superuser over the unix socket
apply_bootstrap() {
    PGPASSWORD="$PGSUPERPASS" psql -h "$PGDATA" -p "$PGPORT" -U postgres -d postgres \
        -v ON_ERROR_STOP=1 -v owner_password=owner_dev -v app_password=app_dev \
        -q -f "$ROOT/db/bootstrap.sql"
}

# Report whether the server is running
db_status() {
    pg_ctl -D "$PGDATA" status
}

# Start in the background, wait for readiness, then bootstrap
db_start() {
    init_cluster
    if ! pg_ctl -D "$PGDATA" status >/dev/null 2>&1; then
        pg_ctl -D "$PGDATA" -w -l "$PGDATA/server.log" \
            -o "-k '$PGDATA' -p $PGPORT -c listen_addresses=127.0.0.1" start >/dev/null
    fi
    apply_bootstrap
}

# Stop the background server
db_stop() {
    pg_ctl -D "$PGDATA" -m fast stop
}

# Run in the foreground for process-compose (no bootstrap here)
db_foreground() {
    init_cluster
    exec postgres -D "$PGDATA" -k "$PGDATA" -p "$PGPORT" -c listen_addresses=127.0.0.1
}

# Dispatch on the subcommand
case "${1:-}" in
    start) db_start ;;
    stop) db_stop ;;
    status) db_status ;;
    foreground) db_foreground ;;
    bootstrap) apply_bootstrap ;;
    *)
        echo "usage: $0 start|stop|status|foreground|bootstrap" >&2
        exit 2
        ;;
esac
