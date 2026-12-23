# Packaging: uv2nix server venv, web bundle, server package, OCI image and checks.
{
  pkgs,
  lib,
  uv2nix,
  pyproject-nix,
  pyproject-build-systems,
}:
let
  python = pkgs.python314;

  # Project version, read once from pyproject.toml (single source of truth for the image tag)
  version = (lib.importTOML ../server/pyproject.toml).project.version;

  # ---- Python: uv2nix workspace rooted at server/ ----
  workspace = uv2nix.lib.workspace.loadWorkspace { workspaceRoot = ../server; };

  # Prefer binary wheels (psycopg-binary, greenlet, argon2 bindings); uv.lock pins every hash
  lockOverlay = workspace.mkPyprojectOverlay { sourcePreference = "wheel"; };

  pythonSet =
    (pkgs.callPackage pyproject-nix.build.packages { inherit python; }).overrideScope
      (
        lib.composeManyExtensions [
          pyproject-build-systems.overlays.default
          lockOverlay
        ]
      );

  # Runtime venv (default dependency group only)
  serverEnv = pythonSet.mkVirtualEnv "openflow-env" workspace.deps.default;
  # Dev venv (with pytest, ruff, pyright, httpx ...) used only by the checks
  devEnv = pythonSet.mkVirtualEnv "openflow-dev-env" workspace.deps.all;

  # ---- Web: Vite bundle built from package-lock.json ----
  webSource = ../web;

  web = pkgs.buildNpmPackage {
    pname = "openflow-web";
    inherit version;
    src = webSource;
    nodejs = pkgs.nodejs_22;
    npmDepsHash = "sha256-1UHm2oxJs3Jut8iN+nrXjxH+ln8L/clIzZOa+zmZS3c=";
    # `npm run build` runs tsc --noEmit && vite build and writes dist/
    installPhase = ''
      runHook preInstall
      cp -r dist $out
      runHook postInstall
    '';
  };

  # ---- Server package: venv + alembic + web dist under share/openflow ----
  server = pkgs.runCommand "openflow-${version}" { } ''
    mkdir -p $out/share/openflow
    # Console scripts (openflow, uvicorn, alembic) come from the venv
    ln -s ${serverEnv}/bin $out/bin
    cp -r ${../server/alembic} $out/share/openflow/alembic
    cp ${../server/alembic.ini} $out/share/openflow/alembic.ini
    ln -s ${web} $out/share/openflow/web
  '';

  # Entrypoint script with its shebang rewritten to a store path bash
  entrypoint = pkgs.runCommand "openflow-entrypoint" { nativeBuildInputs = [ pkgs.bash ]; } ''
    install -Dm755 ${../deploy/entrypoint.sh} $out/bin/openflow-entrypoint
    patchShebangs $out/bin/openflow-entrypoint
  '';

  # ---- OCI image: one process serving API and SPA ----
  serverImage = pkgs.dockerTools.buildLayeredImage {
    name = "openflow";
    tag = version;
    contents = [
      server
      entrypoint
      pkgs.cacert
      # Headless DOCX to PDF conversion (worker), a font and fontconfig so rendered text has glyphs
      pkgs.libreoffice-stable
      pkgs.dejavu_fonts
      pkgs.fontconfig
    ];
    # Writable /tmp for the non-root user, and the document storage dir owned by it so a
    # fresh named volume mounted there inherits the ownership
    fakeRootCommands = ''
      mkdir -p tmp
      chmod 1777 tmp
      mkdir -p var/lib/openflow/files
      chown 1000:1000 var/lib/openflow/files
    '';
    config = {
      Cmd = [ "${entrypoint}/bin/openflow-entrypoint" ];
      User = "1000:1000";
      WorkingDir = "${server}/share/openflow";
      ExposedPorts."8080/tcp" = { };
      Env = [
        # soffice must be on PATH for the worker (SOFFICE_PATH defaults to "soffice")
        "PATH=${server}/bin:${pkgs.libreoffice-stable}/bin"
        # The image has no /etc/fonts: point fontconfig at DejaVu explicitly
        "FONTCONFIG_FILE=${pkgs.makeFontsConf { fontDirectories = [ pkgs.dejavu_fonts ]; }}"
        "WEB_DIST_DIR=${server}/share/openflow/web"
        "SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt"
        "HOME=/tmp"
        "PYTHONUNBUFFERED=1"
      ];
    };
  };

  # ---- Checks ----
  # Writable copy of server/ so tools can write caches next to the sources
  serverSource = ../server;

  # Common attributes for python based checks
  pythonCheck =
    name: nativeBuildInputs: script:
    pkgs.stdenvNoCC.mkDerivation {
      name = "openflow-check-${name}";
      dontUnpack = true;
      inherit nativeBuildInputs;
      buildPhase = ''
        runHook preBuild
        cp -r ${serverSource} server
        chmod -R u+w server
        cd server
        ${script}
        runHook postBuild
      '';
      installPhase = "touch $out";
    };

  # Node based checks reuse the fetched npm dependency cache of the web package
  webCheck =
    name: script:
    pkgs.stdenvNoCC.mkDerivation {
      name = "openflow-check-${name}";
      src = webSource;
      nativeBuildInputs = [
        pkgs.nodejs_22
        pkgs.npmHooks.npmConfigHook
      ];
      inherit (web) npmDeps;
      dontNpmBuild = true;
      buildPhase = ''
        runHook preBuild
        ${script}
        runHook postBuild
      '';
      installPhase = "touch $out";
    };

  checks = {
    # Lint and format check
    ruff = pythonCheck "ruff" [ devEnv ] ''
      ruff check .
      ruff format --check .
    '';

    # Strict type check against the dev venv (resolved through ./.venv per pyproject)
    pyright = pythonCheck "pyright" [ devEnv ] ''
      ln -s ${devEnv} .venv
      # Nix pyright: the PyPI wrapper in the venv downloads node at runtime (no network here)
      ${pkgs.pyright}/bin/pyright
    '';

    # Full test suite against a throwaway Postgres 18 in a short-path temp dir
    pytest = pythonCheck "pytest" [
      devEnv
      pkgs.postgresql_18
      pkgs.mailpit
      pkgs.libreoffice-stable
      pkgs.dejavu_fonts
      pkgs.iproute2
    ] ''
      # tests/test_port_check.py runs ../scripts, which lies outside the server/ copy
      cp -r ${../scripts} ../scripts

      # Unix socket paths are limited to 107 bytes: a short dir under $TMPDIR stays below that
      pg_root="$(mktemp -d -p "$TMPDIR" ofpg.XXXXXX)"
      pg_data="$pg_root/data"
      # Stop the server and clean up even when a later step (including initdb) fails
      trap 'pg_ctl -D "$pg_data" -m immediate stop > /dev/null 2>&1 || true; rm -rf "$pg_root"' EXIT
      echo "socket dir length: ''${#pg_root}"
      [ "''${#pg_root}" -lt 90 ] || { echo "socket dir path too long"; exit 1; }
      superuser_password=dev
      printf '%s' "$superuser_password" > "$pg_root/pwfile"
      initdb -D "$pg_data" --username=postgres --auth=scram-sha-256 \
        --pwfile="$pg_root/pwfile" -E UTF8 --locale=C.UTF-8 \
        --locale-provider=builtin --builtin-locale=C.UTF-8 > /dev/null
      pg_ctl -D "$pg_data" -w -l "$pg_root/server.log" \
        -o "-k $pg_root -c listen_addresses=" start > /dev/null
      PGPASSWORD="$superuser_password" psql -h "$pg_root" -U postgres -d postgres \
        -v ON_ERROR_STOP=1 -v owner_password=owner_dev -v app_password=app_dev \
        -q -f ${../db/bootstrap.sql}
      export TEST_DATABASE_URL="postgresql+psycopg://openflow_app:app_dev@/openflow_test?host=$pg_root"
      export TEST_MIGRATION_DATABASE_URL="postgresql+psycopg://openflow_owner:owner_dev@/openflow_test?host=$pg_root"
      export DATABASE_URL="$TEST_DATABASE_URL"
      export MIGRATION_DATABASE_URL="$TEST_MIGRATION_DATABASE_URL"
      export ALLOWED_ORIGINS="http://localhost"
      # Public development key, never use it elsewhere
      export MFA_ENCRYPTION_KEYS="${import ./mfa-dev-key.nix}"
      pytest -q -p no:cacheprovider
    '';

    # ESLint and TypeScript
    web-lint = webCheck "web-lint" ''
      npm run lint
      npm run typecheck
    '';

    # Vitest
    web-test = webCheck "web-test" ''
      npm test
    '';
  };
in
{
  inherit
    server
    serverImage
    web
    checks
    ;
}
