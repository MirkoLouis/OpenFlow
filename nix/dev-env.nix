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
    ALLOWED_ORIGINS = "http://localhost:8080,http://127.0.0.1:8080";
    # Public development key, never use it elsewhere (defined once in nix/mfa-dev-key.nix)
    MFA_ENCRYPTION_KEYS = import ./mfa-dev-key.nix;
    TEST_DATABASE_URL = "postgresql+psycopg://openflow_app:app_dev@127.0.0.1:54329/openflow_test";
    TEST_MIGRATION_DATABASE_URL = "postgresql+psycopg://openflow_owner:owner_dev@127.0.0.1:54329/openflow_test";
  };

  # Mailpit (SMTP sink, inbox on :8025) settings shared by both apps
  smtpEnv = {
    SMTP_HOST = "127.0.0.1";
    SMTP_PORT = "1025";
    SMTP_TLS = "none";
    SMTP_FROM = "hr@openflow.localhost";
  };

  # Extra variables for the two apps only: kept out of the dev shell so a manual
  # `seed-demo` without --password still generates a random password.
  appEnv = rec {
    # Password for the seeded demo users (seed-demo reads it)
    DEMO_PASSWORD = "openflow-demo";
    # Same password for the Vite dev server's quick-login buttons (only VITE_* reaches the browser;
    # the quick-login buttons exist only in the Vite dev server)
    VITE_DEMO_PASSWORD = DEMO_PASSWORD;
    # Dev delivers straight to Mailpit
    EMAIL_BACKEND = "smtp";
    # Generated PDFs (git-ignored); the API and the worker both require it
    FILE_STORAGE_DIR = "$PWD/.files";
    # A value that is already set wins, so the requirement can be tried in dev
    MFA_REQUIRED = "\${MFA_REQUIRED:-false}";
  }
  // smtpEnv;

  # Demo overrides, exported after appEnv: the flaky backend injects faults so retries show on
  # Operations (no EMAIL_FLAKY_SEED, so every run draws a fresh fault sequence)
  demoEnv = {
    EMAIL_BACKEND = "flaky";
    EMAIL_FLAKY_RATE = "0.3";
    # Demo PDFs live next to the demo database so "rm -rf .demo-data" resets both
    FILE_STORAGE_DIR = "$PWD/.demo-data/files";
    # The guided tour: the server then publishes the sample password on GET /api/demo and requires
    # local ALLOWED_ORIGINS. Only the demo sets it; deployment files never do.
    DEMO_TOUR = "true";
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
    # `ss`, for the launchers' port check
    pkgs.iproute2
    # Headless DOCX to PDF conversion (documents) and a font so rendered text has glyphs
    pkgs.libreoffice-stable
    pkgs.dejavu_fonts
  ];

  inherit env appEnv demoEnv;

  # Shared variables as export lines (dev shell and both apps)
  exports = renderExports env;

  # App-only variables as export lines
  appExports = renderExports appEnv;

  # Demo-only overrides as export lines
  demoExports = renderExports demoEnv;
}
