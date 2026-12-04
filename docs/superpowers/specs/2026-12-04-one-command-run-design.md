# One-command run and setup: Design

## Intent and why

Nix already makes OpenFlow reproducible. It should also be easy to run.
After `git clone`, one command should bring up a working app with data you
can log in to. The people this serves, in order:

1. the author and contributors: the dev loop with hot reload;
2. reviewers and interviewers: the built app with demo data.

Self-hosting buyers get an installer in the later "Self-deploy packaging"
phase, so they are out of scope here. The prerequisite is Nix with flakes,
for everyone, so there is no Docker requirement.

This lands before phase 3 (background work). Phase 3 then adds its worker
to these same commands, so phase 3 is developed and checked with them from
the start.

## Goals

- `nix run .#dev`, run from the repo root right after cloning, does all of
  this:
  - starts Postgres in `./.pgdata` and bootstraps it;
  - runs migrations;
  - seeds the demo orgs if they're missing;
  - starts the API (port 8000) and Vite (port 5173) with hot reload;
  - prints the login URL and the demo credentials.
- `nix run .#demo` runs the built product, not the dev servers:
  - Postgres in its own folder `./.demo-data` on its own port, so it never
    touches the dev database;
  - the Nix-built server, migrated and seeded, serving the API and the built
    frontend together on `http://localhost:8080`.
- Running either command again is safe: data that already exists is kept
  and not re-seeded or re-created.
- Ctrl-C stops everything that command started.
- A `README.md` covering the prerequisite (Nix with flakes), both commands,
  the demo logins, and how to run tests (`nix develop`, then the existing
  commands).

## Non-goals

- A Docker or Compose path for reviewers. `deploy/compose.yaml` stays as it
  is for the installer phase.
- A native Windows path (WSL2 works through Nix), a setup wizard, and
  backup/restore. These belong to the self-deploy phase.
- Phase 3's worker. Phase 3 adds it as one more process here.

## Anti-goals

- The demo writing to the dev database, or the reverse.
- Any manual step between clone and a working login, such as editing
  `.env` files or exporting variables.
- Committed secrets. The fixed demo password exists only for local demo
  data and is printed. Production `seed-demo` without the flag keeps its
  random password.

## Constraints

- It runs from the repo root, because `./.pgdata` and `./.demo-data` are
  relative paths. If it's started from anywhere else, it stops with a clear
  message.
- It reuses the existing `process-compose.yaml`, `scripts/dev-db.sh`,
  `db/bootstrap.sql`, `nix/packaging.nix` (server package with the web
  bundle) and the entrypoint's order: migrate, then serve.
- Dev and demo use the same environment variables. They are defined once in
  Nix and shared by the dev shell's `shellHook` and the apps, never
  duplicated.

## Approaches

- **A. Flake apps that wrap process-compose (picked).** `apps.dev` and
  `apps.demo` are small Nix-built scripts. They have their tools on `PATH`,
  export the shared environment, and run process-compose. The only
  prerequisite is Nix. It reuses everything that exists, and phase 3 adds
  its worker as one more process entry.
- **B. A task runner (`just dev`, `just demo`).** It adds another tool and
  still needs the dev shell around it, so it is two steps or a
  `nix develop -c` prefix. It's no better than A.
- **C. Container demo (`nix run .#demo` loads the image and runs
  Compose).** This is closest to what buyers will run, but it requires
  Docker or Podman plus a Compose tool. That rules it out as a reviewer
  prerequisite. Left for the installer phase.

## Design (decided)

- **`apps.dev`**:
  - a `writeShellApplication` with the dev shell's packages as
    `runtimeInputs`;
  - it exports the shared environment and checks that it's at the repo
    root;
  - it then runs `process-compose up` on the existing `process-compose.yaml`;
  - it adds a `seed` process that runs after `migrate` completes:
    `openflow seed-demo --if-missing --password "$DEMO_PASSWORD"`;
  - it prints a banner with the URL and the logins.
- **`apps.demo`**:
  - a script using a second file, `process-compose.demo.yaml`, with these
    processes:
    1. `db`: Postgres from `./.demo-data` on port 54330;
    2. `db-bootstrap`: `db/bootstrap.sql`;
    3. `migrate`: the packaged `alembic`;
    4. `seed`: as in dev;
    5. `server`: the packaged server with `web_dist_dir` set to the
       packaged web bundle, on port 8080.
  - `./.demo-data` is added to `.gitignore`.
- **`seed-demo` changes**:
  - `--if-missing` exits 0 with "Demo data already present" when `demo-a`
    exists. Without it, the current behavior stays: exit 1.
  - `--password` (or env `DEMO_PASSWORD`) sets the demo password. Without
    it, a random password is generated as today.
  - Both apps use `DEMO_PASSWORD=openflow-demo` and print it.
- **Shared environment**: a Nix attrset of the variables in today's
  `shellHook`, rendered into both the `shellHook` and the apps. The demo
  overrides the port and data directory.
- **Verification**:
  - In a fresh `git clone` in a temp directory, `nix run .#dev` reaches a
    healthy `/api/health`, and logging in as `recruiter@demo-a.test` works.
  - A second run is idempotent.
  - `nix run .#demo` serves the app on 8080 with a working login, while the
    dev DB is untouched.
  - `nix flake check` passes, and there are tests for `--if-missing` and
    `--password`.

## Left to the builder

- Whether the banner is printed by a process-compose process or by the
  wrapper script.
- Whether the shared environment lives in `flake.nix` or `nix/`.
- How `scripts/dev-db.sh` is made to work with the demo's port and data
  directory: parameterize it, or add a sibling script.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
