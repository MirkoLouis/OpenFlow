# Shared dev environment: packages and variables for the dev shell and the apps.
{ pkgs }:
let
  # Variables exported by the dev shell and by `nix run .#dev` / `.#demo`.
  # Values are trusted shell expressions ($PWD, ${VAR:+...}) and are NOT escaped:
  # they are only double-quoted on export, so never put untrusted text in them.
  env = {
    UV_PYTHON_DOWNLOADS = "never";
    # Manylinux wheels (greenlet) need libstdc++ on the loader path
    LD_LIBRARY_PATH = "${pkgs.stdenv.cc.cc.lib}/lib\${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}";
    UV_PYTHON = "${pkgs.python314}/bin/python3.14";
    # Project-local Postgres: paths depend on the working directory (the repo root)
    PGDATA = "$PWD/.pgdata";
    PGHOST = "$PWD/.pgdata";
    PGPORT = "54329";
    DATABASE_URL = "postgresql+psycopg://openflow_app:app_dev@127.0.0.1:54329/openflow";
    MIGRATION_DATABASE_URL = "postgresql+psycopg://openflow_owner:owner_dev@127.0.0.1:54329/openflow";
    # Dev responses show the raising function of internal errors (production hides it)
    EXPOSE_INTERNAL_ORIGIN = "true";
    ALLOWED_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173";
    TEST_DATABASE_URL = "postgresql+psycopg://openflow_app:app_dev@127.0.0.1:54329/openflow_test";
    TEST_MIGRATION_DATABASE_URL = "postgresql+psycopg://openflow_owner:owner_dev@127.0.0.1:54329/openflow_test";
  };

  # Extra variables for the two apps only: kept out of the dev shell so a manual
  # `seed-demo` without --password still generates a random password.
  appEnv = rec {
    # Password for the seeded demo users (seed-demo reads it)
    DEMO_PASSWORD = "openflow-demo";
    # Same password for the Vite dev server's quick-login buttons (only VITE_* reaches the browser;
    # builds never render the buttons)
    VITE_DEMO_PASSWORD = DEMO_PASSWORD;
  };

  # An attribute set rendered as `export K="V"` lines
  renderExports =
    attrs:
    pkgs.lib.concatStringsSep "\n" (
      pkgs.lib.mapAttrsToList (name: value: ''export ${name}="${value}"'') attrs
    );
in
{
  packages = [
    pkgs.python314
    pkgs.uv
    pkgs.nodejs_22
    pkgs.postgresql_18
    pkgs.process-compose
    pkgs.ruff
    pkgs.pyright
    pkgs.mailpit
  ];

  inherit env appEnv;

  # Shared variables as export lines (dev shell and both apps)
  exports = renderExports env;

  # App-only variables as export lines
  appExports = renderExports appEnv;
}
