# OpenFlow

OpenFlow is an applicant tracking system (ATS): jobs, candidates, hiring pipelines, evaluations and role-based access.
It is a FastAPI + Postgres 18 + React app with per-organization data isolation enforced by Postgres row-level security.

## Prerequisite

[Nix](https://nixos.org/download/) with flakes enabled. Linux x86_64 and WSL2 are supported. macOS and aarch64 are not supported yet.
Nothing else needs to be installed (no Docker, no manual `.env`).

## Quick start

```sh
git clone https://github.com/MirkoLouis/OpenFlow.git
cd OpenFlow
nix run .#dev     # development: hot reload, web on :5173, API on :8000
nix run .#demo    # built app on :8080
```

Both commands start their own Postgres, apply migrations, seed demo data and print the URL and logins.
Press Ctrl-C to stop everything they started. Run them from the repository root.
Dev and demo can run side by side (different ports and data directories).
The first run needs network access, and the first demo run builds the app (a few minutes).

## Demo logins

Two organizations, `demo-a` and `demo-b`, each with one user per role: `<role>@demo-a.test` and `<role>@demo-b.test`
(for example `recruiter@demo-a.test`). The password is `openflow-demo`.
In `nix run .#dev`, the login page has "Dev quick login" buttons that fill in a `demo-a` role's
credentials; click Sign in afterwards. Builds (demo, production) never include them.

| Role (`<role>`) | Can do |
|---|---|
| `owner` | Everything, including org settings and backups; the last owner cannot be removed. |
| `hr_admin` | Everything except org settings and backups. |
| `recruiter` | Manages jobs, candidates, applications, communication, documents and reports across the org (cannot override gates). |
| `hiring_manager` | Views and moves or rejects applications for assigned jobs and submits evaluations. |
| `evaluator` | Views assigned jobs and candidates and submits evaluations; sees only their own. |
| `viewer` | Read-only access to everything viewable. |

## Development

```sh
nix develop                              # dev shell: python, uv, node, postgres, ruff, pyright
scripts/dev-db.sh start                  # project Postgres (needed for server tests)
(cd server && uv run pytest -q && uv run ruff check . && uv run pyright)
(cd web && npm test)
nix flake check                          # builds and runs the 5 checks (pytest, ruff, pyright, web-lint, web-test)
```

Flake check results are cached, so an unchanged rerun may print "running 0 flake checks".

## Resetting data

Stop the app, then remove its data directory:

```sh
rm -rf .pgdata        # dev
rm -rf .demo-data     # demo
```

## Troubleshooting

- `Run this from the OpenFlow repository root`: `cd` into the folder that contains `flake.nix`.
- `Postgres in ... is already running`: stop it with `nix develop -c scripts/dev-db.sh stop` (dev) or `nix develop -c pg_ctl -D .demo-data stop` (demo), then run the app again.
- No terminal (CI, scripts, ssh without a TTY): the apps detect this and run without the TUI; the URL and logins are printed first.
- The first run was interrupted during setup: stop the app, remove its data directory (see Resetting data) and run again.
- A port is in use: the apps need 5173, 8000 and 54329 (dev) or 8080 and 54330 (demo). Stop whatever holds the port.

## Docs

- [Blueprint](docs/blueprint.md)
- [Architecture decisions](docs/decisions/)
- [AI disclosure](AI_DISCLOSURE.md)
