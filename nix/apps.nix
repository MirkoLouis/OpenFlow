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

  # Default app wrapper: dev tools only
  mkApp = mkAppWith [ ];

  dev = mkApp "openflow-dev" ''
    ${requireRepoRoot}
    require_repo_root
    ${devEnv.exports}

    # A stray dev Postgres would clash with the one process-compose starts
    if pg_ctl -D "$PGDATA" status > /dev/null 2>&1; then
      echo "Dev Postgres is already running (scripts/dev-db.sh start). Stop it with: scripts/dev-db.sh stop" >&2
      exit 1
    fi

    # --use-uds: the default TCP port 8080 would clash with the demo server
    exec process-compose up --use-uds -f process-compose.yaml "$@"
  '';

  # Built server + built frontend on :8080 against its own Postgres in ./.demo-data
  # curl is the server readiness probe in process-compose.demo.yaml
  demo = mkAppWith [ pkgs.curl ] "openflow-demo" ''
    ${requireRepoRoot}
    require_repo_root
    ${devEnv.exports}

    # Overrides after the shared exports: separate DB on 54330, packaged app on 8080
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

    # --use-uds: the default TCP port 8080 would clash with the demo server
    exec process-compose up --use-uds -f process-compose.demo.yaml "$@"
  '';
in
{
  inherit dev demo;
}
