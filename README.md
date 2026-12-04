# OpenFlow

OpenFlow is an applicant tracking system (ATS): jobs, candidates, hiring pipelines, evaluations and role-based access.
It is a FastAPI + Postgres 18 + React app with per-organization data isolation enforced by Postgres row-level security.

## Prerequisite

[Nix](https://nixos.org/download/) with flakes enabled. Linux, macOS and WSL2 are supported.
Nothing else needs to be installed (no Docker, no manual `.env`).

## Quick start

```sh
git clone https://github.com/MirkoLouis/OpenFlow.git
cd OpenFlow
nix run .#dev     # development: hot reload, web on :5173, API on :8000
nix run .#demo    # built app on :8080
```

Both commands start their own Postgres, apply migrations, seed demo data and print the URL and logins.
Press Ctrl-C to stop everything they started. Run them from the repository root, one at a time.

## Demo logins

Two organizations, `demo-a` and `demo-b`, each with one user per role: `<role>@demo-a.test` and `<role>@demo-b.test`
(for example `recruiter@demo-a.test`). The password is `openflow-demo`.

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
cd server && uv run pytest && uv run ruff check . && uv run pyright
cd web && npm test
nix flake check                          # builds the packages and runs the flake checks
```

## Resetting data

Stop the app, then remove its data directory:

```sh
rm -rf .pgdata        # dev
rm -rf .demo-data     # demo
```

## Troubleshooting

- `Run this from the OpenFlow repository root`: `cd` into the folder that contains `flake.nix`.
- `Dev Postgres is already running`: stop it with `scripts/dev-db.sh stop`, then run `nix run .#dev` again.
- A port is in use: the apps need 5173, 8000 and 54329 (dev) or 8080 and 54330 (demo). Stop whatever holds the port.

## Docs

- [Blueprint](docs/blueprint.md)
- [Architecture decisions](docs/decisions/)
- [AI disclosure](AI_DISCLOSURE.md)
