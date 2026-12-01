{
  description = "OpenFlow: FastAPI + Postgres 18 + React ATS";

  inputs = {
    # Pinned channel for all tooling
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

    # Python packaging inputs (packages are added in Task 8)
    pyproject-nix = {
      url = "github:pyproject-nix/pyproject.nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    uv2nix = {
      url = "github:pyproject-nix/uv2nix";
      inputs.pyproject-nix.follows = "pyproject-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    pyproject-build-systems = {
      url = "github:pyproject-nix/build-system-pkgs";
      inputs.pyproject-nix.follows = "pyproject-nix";
      inputs.uv2nix.follows = "uv2nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = { self, nixpkgs, ... }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
    in
    {
      # Development shell used by every task
      devShells.${system}.default = pkgs.mkShell {
        packages = [
          pkgs.python314
          pkgs.uv
          pkgs.nodejs_22
          pkgs.postgresql_18
          pkgs.process-compose
          pkgs.ruff
          pkgs.pyright
        ];

        # Environment: use the Nix Python, project-local Postgres and DB URLs
        shellHook = ''
          export UV_PYTHON_DOWNLOADS=never
          # Manylinux wheels (greenlet) need libstdc++ on the loader path
          export LD_LIBRARY_PATH="${pkgs.stdenv.cc.cc.lib}/lib''${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
          export UV_PYTHON="${pkgs.python314}/bin/python3.14"
          export PGDATA="$PWD/.pgdata"
          export PGHOST="$PWD/.pgdata"
          export PGPORT=54329
          export DATABASE_URL="postgresql+psycopg://openflow_app:app_dev@127.0.0.1:54329/openflow"
          export MIGRATION_DATABASE_URL="postgresql+psycopg://openflow_owner:owner_dev@127.0.0.1:54329/openflow"
          export ALLOWED_ORIGINS="http://localhost:5173,http://127.0.0.1:5173"
          export TEST_DATABASE_URL="postgresql+psycopg://openflow_app:app_dev@127.0.0.1:54329/openflow_test"
          export TEST_MIGRATION_DATABASE_URL="postgresql+psycopg://openflow_owner:owner_dev@127.0.0.1:54329/openflow_test"
        '';
      };
    };
}
