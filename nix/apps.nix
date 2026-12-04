# Flake apps: `nix run .#dev` (and `.#demo`, added in the next task).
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

  # Wrap a script as a flake app with the dev tools on PATH
  mkApp =
    name: text:
    let
      drv = pkgs.writeShellApplication {
        inherit name text;
        runtimeInputs = devEnv.packages;
      };
    in
    {
      type = "app";
      program = "${drv}/bin/${name}";
    };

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
in
{
  inherit dev;
}
