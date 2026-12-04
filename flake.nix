{
  description = "OpenFlow: FastAPI + Postgres 18 + React ATS";

  inputs = {
    # Pinned channel for all tooling
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

    # Python packaging inputs (uv2nix builds the server venv from uv.lock)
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

  outputs = { self, nixpkgs, uv2nix, pyproject-nix, pyproject-build-systems, ... }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      lib = nixpkgs.lib;
      devEnv = import ./nix/dev-env.nix { inherit pkgs; };
      apps = import ./nix/apps.nix { inherit pkgs devEnv; inherit (packaging) server; };
      packaging = import ./nix/packaging.nix {
        inherit pkgs lib uv2nix pyproject-nix pyproject-build-systems;
      };
    in
    {
      # Server venv + web bundle, the single deployable image and CI checks
      packages.${system} = {
        inherit (packaging) server serverImage web;
        default = packaging.server;
      };
      checks.${system} = packaging.checks;

      # Flake apps: one-command dev stack
      apps.${system} = apps;

      # Development shell used by every task
      devShells.${system}.default = pkgs.mkShell {
        inherit (devEnv) packages;

        # Environment shared with the apps (see nix/dev-env.nix)
        shellHook = devEnv.exports;
      };
    };
}
