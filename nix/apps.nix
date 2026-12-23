# Flake apps: `nix run .#dev` and `nix run .#demo`.
{
  pkgs,
  devEnv,
  server,
}:
let
  # Shell function shared by every app script: both only work from the repo root
  requireRepoRoot = ''
    # Exit unless the working directory is the repository root
    require_repo_root() {
      if [ -f ./flake.nix ] && [ -f ./process-compose.yaml ]; then
        return 0
      fi
      echo "Run this from the OpenFlow repository root (the folder with flake.nix)." >&2
      exit 1
    }
  '';

  # Shell functions shared by both apps: Postgres guard and the login hint
  sharedFunctions = ''
    # Exit if a Postgres already runs in data dir $1; $2 says how to stop it
    require_postgres_stopped() {
      if ! pg_ctl -D "$1" status > /dev/null 2>&1; then
        return 0
      fi
      echo "Postgres in $1 is already running and would clash with the one process-compose starts." >&2
      echo "Stop it with: $2" >&2
      exit 1
    }

    # Run headless when stdout is not a terminal, then print the URL ($1) and logins
    announce_and_configure_tui() {
      if [ ! -t 1 ]; then
        export PC_DISABLE_TUI=1
      fi
      echo "OpenFlow: $1 - log in as <role>@demo-a.test / $DEMO_PASSWORD (roles: owner, hr_admin, recruiter, hiring_manager, evaluator, viewer; in the TUI the banner process shows this again once seeding is done)"
    }
  '';

  # Wrap a script as a flake app with the dev tools (plus extraInputs) on PATH
  mkAppWith =
    extraInputs: name: text:
    let
      drv = pkgs.writeShellApplication {
        inherit name text;
        runtimeInputs = devEnv.packages ++ extraInputs;
      };
    in
    {
      type = "app";
      program = "${drv}/bin/${name}";
    };

  # Default app wrapper: dev tools plus curl (the Mailpit and server readiness probes)
  mkApp = mkAppWith [ pkgs.curl ];

  dev = mkApp "openflow-dev" ''
    ${requireRepoRoot}
    ${sharedFunctions}
    require_repo_root
    ${devEnv.exports}
    ${devEnv.appExports}

    # A stray dev Postgres would clash with the one process-compose starts
    require_postgres_stopped "$PGDATA" "nix develop -c scripts/dev-db.sh stop"
    # Name whoever already holds a port this app needs, before anything starts
    scripts/require-free-ports.sh 8080 8000 1025 8025
    announce_and_configure_tui "http://localhost:8080"

    # --use-uds: the default TCP port 8080 would clash with the web address
    exec process-compose up --use-uds -f process-compose.yaml "$@"
  '';

  # Built server + built frontend on :8080 against its own Postgres in ./.demo-data
  # curl is the server readiness probe in process-compose.demo.yaml
  demo = mkApp "openflow-demo" ''
    ${requireRepoRoot}
    ${sharedFunctions}
    require_repo_root
    ${devEnv.exports}
    ${devEnv.appExports}
    ${devEnv.demoExports}

    # Overrides after the shared exports: separate DB on 54330, packaged app on 8080.
    # TEST_* URLs keep pointing at the dev DB on purpose: tests run in `nix develop`, not in the demo.
    export PGDATA="$PWD/.demo-data"
    export PGHOST="$PWD/.demo-data"
    export PGPORT=54330
    export DATABASE_URL="postgresql+psycopg://openflow_app:app_dev@127.0.0.1:54330/openflow"
    export MIGRATION_DATABASE_URL="postgresql+psycopg://openflow_owner:owner_dev@127.0.0.1:54330/openflow"
    export OPENFLOW_SHARE="${server}/share/openflow"
    export WEB_DIST_DIR="$OPENFLOW_SHARE/web"
    export ALLOWED_ORIGINS="http://localhost:8080"
    export COOKIE_SECURE=false
    export PATH="${server}/bin:$PATH"

    # A demo Postgres from another terminal would clash with this one
    require_postgres_stopped "$PGDATA" "Ctrl-C in the terminal running the demo, or: nix develop -c pg_ctl -D .demo-data stop"
    # Name whoever already holds a port this app needs, before anything starts
    scripts/require-free-ports.sh 8080 1025 8025
    announce_and_configure_tui "http://localhost:8080"

    # --use-uds: the default TCP port 8080 would clash with the web address
    exec process-compose up --use-uds -f process-compose.demo.yaml "$@"
  '';
in
{
  inherit dev demo;
}
