# One-Command Run and Setup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After `git clone`, `nix run .#dev` starts the dev loop with seeded demo data, and `nix run .#demo` runs the built app with demo data on `localhost:8080`.

**Architecture:** Two flake apps (`writeShellApplication`) put the dev tools
on `PATH`, export one shared environment defined in Nix, check they're at
the repo root, and run process-compose. Dev uses the existing
`process-compose.yaml` plus `seed` and `banner` processes. Demo uses a new
`process-compose.demo.yaml` that runs the packaged server against its own
Postgres in `./.demo-data` on port 54330. `seed-demo` gains `--if-missing`
and `--password`, so seeding is safe to repeat.

**Tech Stack:** Nix flakes (`writeShellApplication`), process-compose, Typer CLI, pytest.

**Spec:** `docs/superpowers/specs/2026-12-04-one-command-run-design.md`

## Global Constraints

- The only prerequisite is Nix with flakes. No Docker, and no manual `.env`
  or exported variables between clone and a working login.
- Both apps run only from the repo root. Anywhere else they exit non-zero
  with: `Run this from the OpenFlow repository root (the folder with flake.nix).`
- The dev setup uses Postgres in `./.pgdata` on port 54329, the API on 8000
  and Vite on 5173.
- The demo uses Postgres in `./.demo-data` on port 54330 and the server on
  8080. It never touches `./.pgdata`.
- The demo password is `openflow-demo`, set through `DEMO_PASSWORD` and
  printed. `seed-demo` without `--password` keeps its random password.
- The environment variables are defined once in Nix (`nix/dev-env.nix`) and
  shared by the dev shell's `shellHook` and both apps.
- process-compose runs with `--use-uds`. Its default TCP port is 8080,
  which would clash with the demo server.
- Ctrl-C stops every process an app started.
- Follow the project CLAUDE.md conventions: 4-space indent, a comment on
  every function, loop and conditional, Conventional Commits, and
  `Co-Authored-By` as the only trailer.

## Review Focus

- **Dev Postgres already running** (started earlier with
  `scripts/dev-db.sh start`): `nix run .#dev` should say so and how to stop
  it, not fail on a Postgres lock file. Pinned in Task 2, step 4.
- **Second run of either app:** the existing data is kept, seeding reports
  "Demo data already present", and everything comes up. Pinned in Task 1
  (`test_seed_demo_if_missing_is_idempotent`) and in the Task 2 and 3
  verification.
- **Dev and demo running at the same time:** both work, because their
  ports and data folders differ. Pinned in Task 3, step 4.
- **Started from a subdirectory** (e.g. `server/`): exits with the root
  message above. Pinned in Task 2, step 4.
- **A `DEMO_PASSWORD` shorter than 8 characters:** clear error, exit 1,
  nothing seeded. Pinned in Task 1 (`test_seed_demo_rejects_short_password`).

---

## File map

```
nix/dev-env.nix                      # shared env attrset + shell export renderer (new)
nix/apps.nix                         # apps.dev and apps.demo (new)
flake.nix                            # shellHook from dev-env.nix; apps output
process-compose.yaml                 # + seed, banner processes
process-compose.demo.yaml            # demo stack (new)
.gitignore                           # + .demo-data/
server/openflow/services/demo.py     # seed_demo(password=None)
server/openflow/cli.py               # seed-demo --if-missing --password
server/tests/test_e2e_pipelines.py   # CLI tests
README.md                            # new
```

### Task 1: Repeatable `seed-demo` with a chosen password

**Files:**
- Modify: `server/openflow/services/demo.py` (`seed_demo`)
- Modify: `server/openflow/cli.py` (`seed_demo_command`, `seed_demo_in_database`)
- Test: `server/tests/test_e2e_pipelines.py`

**Interfaces:**
- Produces:
  - `seed_demo(session, password: str | None = None) -> DemoSummary`. The
    password is used as given; `None` means `new_demo_password()`. A
    password shorter than `PASSWORD_MIN_LENGTH` (from `services/orgs.py`)
    raises `ValidationFailed` before anything is written.
  - CLI: `openflow seed-demo [--if-missing] [--password TEXT]`.
    `--password` also reads env `DEMO_PASSWORD` (Typer `envvar`).
    - With `--if-missing`, a `Conflict` with code `demo_exists` prints
      `Demo data already present` and exits 0.
    - Without the flag, the current behavior stays: exit 1.
    - When `--password` was given, the output line reads
      `Password: <value>`. Keep the existing header line for the random
      case.

- [ ] **Step 1: Write failing tests** in `test_e2e_pipelines.py`, using the
  existing `cli_database_env` fixture and the `asyncio.to_thread(runner.invoke, …)` pattern:

```python
async def test_seed_demo_uses_given_password(cli_database_env, client):
    result = await asyncio.to_thread(runner.invoke, app, ["seed-demo", "--password", "openflow-demo"])
    assert result.exit_code == 0 and "Password: openflow-demo" in result.stdout
    # login as recruiter@demo-a.test with "openflow-demo" → 200 (reuse the existing login helper)

async def test_seed_demo_reads_password_from_env(cli_database_env, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "openflow-demo")
    result = await asyncio.to_thread(runner.invoke, app, ["seed-demo"])
    assert "Password: openflow-demo" in result.stdout

async def test_seed_demo_if_missing_is_idempotent(cli_database_env, owner_engine):
    first = await asyncio.to_thread(runner.invoke, app, ["seed-demo", "--if-missing", "--password", "openflow-demo"])
    second = await asyncio.to_thread(runner.invoke, app, ["seed-demo", "--if-missing", "--password", "openflow-demo"])
    assert first.exit_code == 0 and second.exit_code == 0
    assert "Demo data already present" in second.stdout
    assert await count_rows(owner_engine, "demo-a", "candidates") == 12   # not doubled

async def test_seed_demo_rejects_short_password(cli_database_env, owner_engine):
    result = await asyncio.to_thread(runner.invoke, app, ["seed-demo", "--password", "short"])
    assert result.exit_code == 1 and "at least 8 characters" in result.output
    # demo-a was not created (query orgs via auth_find_user / owner count as the existing test does)
```

- [ ] **Step 2: Run them and confirm they fail.**
  `cd server && nix develop -c uv run pytest tests/test_e2e_pipelines.py -q -k seed_demo`.
  Expected: FAIL, because the `--password` and `--if-missing` options don't
  exist yet.
- [ ] **Step 3: Implement** the interfaces above. `test_seed_demo_runs_once`
  must keep passing unchanged.
- [ ] **Step 4: Run the full verification and confirm it passes.**
  `nix develop -c uv run pytest -q && nix develop -c uv run ruff check . && nix develop -c uv run pyright`.
- [ ] **Step 5: Commit:** `feat(cli): make seed-demo repeatable with a chosen password`.

### Task 2: Shared environment and `nix run .#dev`

**Files:**
- Create: `nix/dev-env.nix`, `nix/apps.nix`
- Modify: `flake.nix` (the `shellHook` comes from `dev-env.nix`; add `apps.${system}.dev`), `process-compose.yaml`

**Interfaces:**
- Consumes: `openflow seed-demo --if-missing` with `DEMO_PASSWORD`, from Task 1.
- Produces:
  - `nix/dev-env.nix`: `{ pkgs }: { packages = [...]; env = { ... }; exports = "<export lines>"; }`.
    - `packages` is the list the dev shell uses today.
    - `env` holds today's `shellHook` variables. `PGDATA`, `PGHOST`,
      `PGPORT` and the two DB URLs that depend on the working directory stay
      as shell expressions (`$PWD/...`).
    - `DEMO_PASSWORD=openflow-demo` is added.
    - `exports` renders `env` as `export K="V"` lines. Both the `shellHook`
      and the apps use it.
  - `nix/apps.nix`: `{ pkgs, devEnv, server }: { dev = …; demo = …; }`.
    Each is a flake app (`{ type = "app"; program = "${drv}/bin/<name>"; }`)
    built with `writeShellApplication`, with `runtimeInputs = devEnv.packages`.
    Task 3 fills in `demo`.
  - A shared shell function `require_repo_root` in the apps' script text:
    it requires `./flake.nix` and `./process-compose.yaml`, and otherwise
    prints the root message from the Global Constraints and exits 1.
  - `process-compose.yaml` additions:
    - `seed`: `cd server && uv run openflow seed-demo --if-missing`, run once
      `migrate` has completed successfully.
    - `banner`: run once `seed` has completed. It prints
      `OpenFlow dev: http://localhost:5173 — log in as <role>@demo-a.test / openflow-demo (roles: owner, hr_admin, recruiter, hiring_manager, evaluator, viewer)`.

- [ ] **Step 1: Create `nix/dev-env.nix`** and switch the `flake.nix` dev
  shell to use `devEnv.packages` and `devEnv.exports`. Check that nothing
  changed: `nix develop -c bash -c 'echo $DATABASE_URL $UV_PYTHON'` prints
  the same values as on `main`, and `cd server && nix develop -c uv run pytest -q`
  still passes.
- [ ] **Step 2: Add `apps.dev`.** The script runs `require_repo_root`, then
  `eval`s the exports. If `pg_ctl -D "$PGDATA" status` reports a running
  server, it prints
  `Dev Postgres is already running (scripts/dev-db.sh start). Stop it with: scripts/dev-db.sh stop`
  and exits 1. Otherwise it runs
  `exec process-compose up --use-uds -f process-compose.yaml "$@"`.
- [ ] **Step 3: Add the `seed` and `banner` processes** to
  `process-compose.yaml` as described in Interfaces.
- [ ] **Step 4: Verify.** Run from the repo root with the dev DB stopped.
  - `nix run .#dev`: within 2 minutes, `curl -s localhost:8000/api/health`
    shows `"database":"ok"`, the banner appears, and logging in as
    `recruiter@demo-a.test` / `openflow-demo` via `curl` returns 200.
  - Ctrl-C leaves no `postgres` or `uvicorn` processes behind
    (`pgrep -f 54329` is empty).
  - Running `nix run .#dev` again prints "Demo data already present", and
    the login still works.
  - `cd server && nix run ..#dev` exits 1 with the root message.
  - Running `scripts/dev-db.sh start` and then `nix run .#dev` prints the
    already-running message.
- [ ] **Step 5: Commit:** `feat(nix): add nix run .#dev with shared env and auto-seeding`.

### Task 3: `nix run .#demo`

**Files:**
- Create: `process-compose.demo.yaml`
- Modify: `nix/apps.nix` (`demo`), `flake.nix` (`apps.${system}.demo`), `.gitignore` (`.demo-data/`)

**Interfaces:**
- Consumes: `devEnv` and `require_repo_root` from Task 2;
  `packaging.server`, which has `bin/{openflow,alembic,uvicorn}` and
  `share/openflow/{alembic,alembic.ini,web}`.
- Produces:
  - The `demo` script runs `require_repo_root` and exports `devEnv` with
    these overrides:
    - `PGDATA=$PWD/.demo-data`, `PGHOST=$PWD/.demo-data`, `PGPORT=54330`;
    - `DATABASE_URL` and `MIGRATION_DATABASE_URL` on port 54330, database
      `openflow`;
    - `OPENFLOW_SHARE=<server>/share/openflow`;
    - `WEB_DIST_DIR=$OPENFLOW_SHARE/web`;
    - `ALLOWED_ORIGINS=http://localhost:8080`, `COOKIE_SECURE=false`;
    - `PATH` gains `<server>/bin` first.

    It then runs
    `exec process-compose up --use-uds -f process-compose.demo.yaml "$@"`.
  - `process-compose.demo.yaml` processes:
    - `db`: `scripts/dev-db.sh foreground`. The script already reads
      `PGDATA` and `PGPORT`. Readiness probe:
      `pg_isready -h 127.0.0.1 -p 54330`.
    - `db-bootstrap`: `scripts/dev-db.sh bootstrap`.
    - `migrate`: `cd "$OPENFLOW_SHARE" && alembic -c alembic.ini upgrade head`.
    - `seed`: `openflow seed-demo --if-missing`.
    - `server`:
      `cd "$OPENFLOW_SHARE" && uvicorn openflow.main:create_app --factory --host 127.0.0.1 --port 8080`.
      It starts after `seed` and is ready when
      `curl -sf http://127.0.0.1:8080/api/health` succeeds.
    - `banner`:
      `OpenFlow demo: http://localhost:8080 — log in as <role>@demo-a.test / openflow-demo`.

    The dependencies chain each process on the previous one completing
    successfully, in the same way as `process-compose.yaml`.

- [ ] **Step 1: Add `.demo-data/`** to `.gitignore`, create
  `process-compose.demo.yaml`, and add the `demo` app to the flake.
- [ ] **Step 2: Verify the first run.**
  - `nix run .#demo` builds the server package and brings the stack up.
  - `curl -s localhost:8080/api/health` returns `{"status":"ok","database":"ok"}`.
  - `curl -s localhost:8080/` returns the SPA's `index.html`.
  - Logging in as `recruiter@demo-a.test` / `openflow-demo` on 8080
    returns 200.
  - `./.demo-data/PG_VERSION` exists.
- [ ] **Step 3: Verify a second run.** It prints "Demo data already
  present", and the login works.
- [ ] **Step 4: Verify dev and demo side by side.** With `nix run .#dev`
  running in one terminal and `nix run .#demo` in another, both health
  checks are ok. Then, with both stopped,
  `nix develop -c psql -h "$PWD/.pgdata" -p 54329 -U openflow_owner -d openflow -c "select count(*) from orgs"`
  shows the dev DB's own count, unchanged by the demo. Use password
  `owner_dev` via `PGPASSWORD`. RLS hides rows without an org context, so
  compare against the count taken before the demo run.
- [ ] **Step 5: Commit:** `feat(nix): add nix run .#demo running the built app on :8080`.

### Task 4: README, fresh-clone check, PR

**Files:**
- Create: `README.md`
- Modify: `AI_DISCLOSURE.md` (add an "Agent sessions" row)

- [ ] **Step 1: Write `README.md`** with these sections:
  - **What OpenFlow is:** two lines.
  - **Prerequisite:** Nix with flakes enabled. Link the official installer
    and say that Linux, macOS and WSL2 are supported.
  - **Quick start:** `git clone …`, `cd OpenFlow`, then
    `nix run .#dev` (dev, hot reload, ports 5173/8000) or `nix run .#demo`
    (built app on 8080).
  - **Demo logins:** the six roles at `@demo-a.test` / `@demo-b.test`,
    password `openflow-demo`, plus what each role can do (one line each,
    from the presets).
  - **Development:** `nix develop`, then the server and web test, lint and
    type commands from CLAUDE.md, and `nix flake check`.
  - **Resetting data:** stop the app, then `rm -rf .pgdata` or
    `rm -rf .demo-data`.
  - **Troubleshooting:**
    - the dev DB is already running, so run `scripts/dev-db.sh stop`;
    - a port is in use (5173, 8000, 8080, 54329, 54330);
    - you're not at the repo root.
  - **Docs:** links to the blueprint, the decisions and `AI_DISCLOSURE.md`.
- [ ] **Step 2: Do the fresh-clone check.** Clone the branch into a temp
  directory with `git clone -b feat/one-command-run <repo path> <tmp>`, then
  run `nix run .#dev` and `nix run .#demo` there. Run them one after the
  other, because both copies would want the same ports.
  - For each one: the health check is ok, the recruiter login returns 200,
    and Ctrl-C leaves no processes behind.
  - Delete the temp clone afterwards.
- [ ] **Step 3: Run `nix flake check -L 2>&1 | tail -n 20`** and confirm it
  passes.
- [ ] **Step 4: Add the `AI_DISCLOSURE.md` row and commit:**
  `docs: add readme with one-command quick start`.
- [ ] **Step 5: Run the `spec-reviewer` subagent** on the diff against
  `main`, with this plan and the spec. Fix any blocking gaps.
- [ ] **Step 6: Ask before pushing.** Then open the PR with `--body-file`.
  The diff is probably under 100 lines of logic, so post the inline review
  only if the change ends up over about 100 lines.
