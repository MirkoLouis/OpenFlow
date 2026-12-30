# OpenFlow

OpenFlow is an applicant tracking system (ATS): jobs, candidates, hiring pipelines, evaluations and role-based access.
It is a FastAPI + Postgres 18 + React app with per-organization data isolation enforced by Postgres row-level security.

## Prerequisite

[Nix](https://nixos.org/download/) with flakes enabled. Linux x86_64 and WSL2 are supported. macOS and aarch64 are not supported yet.
Nothing else needs to be installed (no Docker, no manual `.env`).

## Quick start

| | `nix run .#demo` | `nix run .#dev` | `nix run .#prod` (planned) |
|---|---|---|---|
| For | Learning what OpenFlow does | Changing the code | Real hiring |
| Runs | The finished build, with the tour | Live source, hot reload | The finished build, no tour |
| Address | http://localhost:8080 | http://localhost:8080 | Set by the operator |
| Data | Sample data in `.demo-data` | Sample data in `.pgdata` | The organization's own |
| Email | Local inbox, 30% of sends fail on purpose | Local inbox | Really sent |

```sh
git clone https://github.com/MirkoLouis/OpenFlow.git
cd OpenFlow
nix run .#demo    # new here? built app on :8080, with a guided tour
nix run .#dev     # development: hot reload, web on :8080, API on :8000
```

Both commands also start [Mailpit](https://mailpit.axllent.org/), a ready-made test inbox: it catches every email the worker sends, so nothing leaves your computer. Read them at http://localhost:8025.
It is only for dev and demo. A real installation sends through your own mail server (`SMTP_*` in `deploy/.env`) and does not include Mailpit.

Both commands start their own Postgres, apply migrations, seed demo data and print the URL and logins.
Press Ctrl-C to stop everything they started. Run them from the repository root.
Run only one of them at a time: both serve on port 8080. Their data directories are separate.
The first run needs network access, and the first demo run builds the app (a few minutes).

## Guided tour

`nix run .#demo` shows a tour on the login page. It has 11 steps that you do yourself in the real pages as the sample users:
jobs and the board, moves, email, gates, evaluation forms, history, documents, notifications, background jobs, roles and teams, and organizations.
A step is ticked only when it really happened, and every step can be skipped. The panel at the left can be collapsed.

- The tour is on only when the server runs with `DEMO_TOUR=true`, which `nix run .#demo` sets. `nix run .#dev` does not set it, so the tour is off there.
  To try it in dev: `env DEMO_TOUR=true nix run .#dev`.
- With `DEMO_TOUR` on, the server publishes the sample password on `GET /api/demo` and refuses to start unless every `ALLOWED_ORIGINS` entry is `localhost`, `127.0.0.1` or `::1`.
  Deployment files never set it, so a production build has no tour and no login buttons.
- The steps change the data. To start over: stop the demo with Ctrl-C, run `rm -rf .demo-data`, then `nix run .#demo`.
- Design: [ADR 0014](docs/decisions/0014-guided-demo-tour.md).

## Demo logins

Two organizations, `demo-a` and `demo-b`, each with one user per role. The usernames are `<role>@demo-a.test` and `<role>@demo-b.test`
(for example `recruiter@demo-a.test`). The password is `openflow-demo`.
Each organization also has a second evaluator, `evaluator2@<org>.test`, who is on no job team: they see no jobs and get no notifications.
In `nix run .#dev`, the login page has "Dev quick login" buttons that fill in a `demo-a` user's
credentials; click Sign in afterwards. In the demo, the tour's login card has similar buttons (the server hands out the sample password only while `DEMO_TOUR` is on).
Production never shows either, because `DEMO_TOUR` is off there and the Vite dev server is not part of the build.

| Role (`<role>`) | Can do |
|---|---|
| `owner` | Everything, including org settings and backups; the last owner cannot be removed. |
| `hr_admin` | Everything except org settings and backups. |
| `recruiter` | Manages jobs, candidates, applications, communication, documents and reports across the org (cannot override gates). |
| `hiring_manager` | Views and moves or rejects applications for assigned jobs and submits evaluations. |
| `evaluator` | Views assigned jobs and candidates and submits evaluations; sees only their own. |
| `viewer` | Read-only access to everything viewable. |

## Usernames

Staff sign in with a username; an email address is optional and only contact information.
Accounts from before usernames existed keep signing in with their email address, which is now their username.
Design: [ADR 0016](docs/decisions/0016-usernames.md).

## Users

The Users link in the header opens the list of everyone in your organization, with their roles, privileges and MFA state.
With the preset roles, `owner` and `hr_admin` see it.

- **Creating:** "Create user" asks for name, username and optionally an email address, then the roles, then your own password. Every other change on these pages asks for your password too.
- **Limits:** you can assign only roles within your own permissions, and change only users who have nothing you lack. You cannot change your own roles or MFA setting, reset or deactivate yourself, and at least one active owner stays.
- **Temporary password:** such as `mango-river-42`. It is shown once, so hand it over before you leave the page; the app sends no email. It is valid for 7 days.
- **First sign-in:** the user signs in with it and chooses their own password of at least 8 characters, then sets up MFA if they need it. Until they have chosen, the temporary password keeps working.
- **New temporary password:** "Edit" on the user, then "New temporary password". Use it for a forgotten, lost or expired one. It signs the user out everywhere; an authenticator stays.
- **Leaving:** "Deactivate" on the same page signs the user out and blocks sign-in; "Reactivate" lets them sign in again with the password they had. Users are not deleted. Inactive users are listed when "Active only" is off.
- **MFA:** the create and edit forms say whether the user must use it: "Follow the roles" (the default), "Required" or "Not required". A change applies from the user's next request. "Not required" does not remove an authenticator they already have.
- **Reset MFA:** "Edit" on the user, then "Reset MFA", for a lost phone without recovery codes. It signs the user out everywhere, and if they need MFA they set it up again at the next sign-in.
- Design: [ADR 0017](docs/decisions/0017-user-management.md) and, for MFA, [ADR 0018](docs/decisions/0018-mfa-per-user.md).

## Multi-factor sign-in

Users whose role can change access, export data or see the user list sign in with a password and a 6-digit code from an authenticator app (any TOTP app).
With the preset roles these are `owner`, `hr_admin` and `recruiter`; a custom role counts as soon as it holds one of the permissions in `server/openflow/core/mfa_policy.py`.
An admin can decide otherwise for each user (see [Users](#users)).

- **New organization:** the owner made by `openflow create-org` is asked at the first sign-in whether their own account needs a code. Afterwards only another admin with the same privileges can change that.
- **First sign-in:** after the password, the page shows a QR code to scan, asks for the first code and then shows ten recovery codes, once. Save them.
- **Wrong codes:** five in a row lock the code step for 5 minutes, and every five more double that, up to an hour.
- **Your own account:** click your name in the header to turn MFA on, move to a new phone, create new recovery codes or turn MFA off (not while your account needs it). Each change asks for your password, and for a code if MFA is on, and signs out your other devices.
- **Lost phone:** "Use a recovery code" on the code step; each works once. Then replace the authenticator on your account page, with another recovery code. Without recovery codes, an admin uses "Reset MFA" on the user's edit page. If no admin can, whoever runs the server resets the user (in `deploy/`, with the server running):

  ```sh
  docker compose exec server openflow reset-mfa --username ada
  ```

- **Encryption key:** `MFA_ENCRYPTION_KEYS` encrypts the authenticator secrets, and the server does not start without it. Back it up apart from the database: if it is lost, every user with MFA has to be reset, and recovery codes do not help.
  To replace it, put the new key first and keep the old one after a comma. Keep the old one until everyone who set up MFA with it has replaced their authenticator on the account page.
- **Upgrading an existing deploy:** copy the `MFA_ENCRYPTION_KEYS` lines from `deploy/.env.example` to your `deploy/.env`, load the new image, run the command shown there and put the key it prints in place of `change-me-mfa-key`. The server does not start with the placeholder. Users who must use MFA are signed out once and set it up at the next sign-in.
- **Dev and demo** do not ask for it (`MFA_REQUIRED=false`, which the server accepts only with local addresses). To try it in dev: `env MFA_REQUIRED=true nix run .#dev`.
- Design: [ADR 0015](docs/decisions/0015-multi-factor-sign-in.md) and [ADR 0018](docs/decisions/0018-mfa-per-user.md).

## Development

```sh
nix develop                              # dev shell: python, uv, node, postgres, ruff, pyright
scripts/dev-db.sh start                  # project Postgres (needed for server tests)
(cd server && uv run pytest -q && uv run ruff check . && uv run pyright)
(cd web && npm test)
nix flake check                          # builds and runs the 5 checks (pytest, ruff, pyright, web-lint, web-test)
```

Flake check results are cached, so an unchanged rerun may print "running 0 flake checks".
CI (`.github/workflows/ci.yml`) runs `nix flake check` on every pull request and on pushes to `main`.

## Background worker

`nix run .#dev` and `nix run .#demo` start a `worker` process next to the API.
It runs the transactional outbox (`background_jobs`): moving an application into a stage enqueues that stage's `on_enter` actions, and the worker claims and runs them.

```sh
openflow worker [--concurrency 4] [--once] [--lease-seconds 120] [--poll-seconds 5] \
    [--shutdown-grace-seconds 30] [--health-file PATH]
```

- It reads `DATABASE_URL` from the environment, wakes on `LISTEN/NOTIFY` and polls as a fallback.
- `--once` drains the queue and exits; `--health-file` is refreshed every 5 s while the worker runs and used for the readiness probe.
- Jobs and their attempt history are on the Operations page (permission `jobs.view`; dead jobs can be retried with `jobs.retry`).
- It handles all four stage actions: `send_email`, `generate_document`, `notify_role` and `remind_after_days`. A job kind without a handler stays `queued`.
- Email:
  - `EMAIL_BACKEND` selects `smtp` (real delivery; dev uses Mailpit on 127.0.0.1:1025), `mock_api` (a provider stand-in that deduplicates by idempotency key) or `flaky` (mock_api plus injected timeouts, 503s and dropped acknowledgements at `EMAIL_FLAKY_RATE`, optionally seeded with `EMAIL_FLAKY_SEED`).
  - `nix run .#dev` uses `smtp`; `nix run .#demo` uses `flaky` at 0.3, so retries show on Operations.
  - Settings: `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, `SMTP_TLS` (`none`, `starttls`, `tls`), optional `SMTP_USER`/`SMTP_PASSWORD`. The worker exits with `config.missing_setting` if they are missing, and refuses `SMTP_USER` with `SMTP_TLS=none` unless the host is loopback.
  - Mailpit is dev/demo only; the compose deployment has no Mailpit, always uses the `smtp` backend and needs a real SMTP server.
  - Upgrading an existing deploy: add the `SMTP_*` variables to your `deploy/.env` (copy them from `deploy/.env.example`); compose refuses to start the worker without them.
- The compose deployment runs it as the `worker` service. Design: [ADR 0010](docs/decisions/0010-outbox-and-worker.md), email: [ADR 0011](docs/decisions/0011-email-delivery.md).

## Documents

The `generate_document` action renders a DOCX template (docxtpl), converts it to PDF with headless LibreOffice and stores the PDF; the application panel lists, previews (pdf.js) and downloads it.

- Where the PDFs live (`FILE_STORAGE_DIR`, required by the API and the worker): `.files/` in dev, `.demo-data/files/` in the demo (both git-ignored; see Resetting data), the `files` volume at `/var/lib/openflow/files` in the compose deployment.
- The dev shell and both apps ship LibreOffice and DejaVu fonts. Optional worker settings: `SOFFICE_PATH` (default `soffice`), `LIBREOFFICE_TIMEOUT_SECONDS` (60), `LIBREOFFICE_MAX_CONCURRENT` (2).
- Image size: the server image grows from 128.4 MiB to 977.5 MiB (compressed archive) because it now contains LibreOffice.
- Design: [ADR 0012](docs/decisions/0012-document-generation.md).

## Notifications

The bell in the header shows the signed-in user's notifications and unread count. It refreshes every 30 seconds and when the window gets focus.

- `notify_role` tells the holders of one role that an application entered a stage.
- `remind_after_days` tells the users who can move the application that it is still in the stage. It does nothing if the application has moved since.
- Both reach only active users whose scope covers the application, for example an evaluator on that job's team. If nobody qualifies, or a reminder is stale, the job's attempt on the Operations page says so.
- Access is checked when the job runs: after a role, permission or user is removed, the next job no longer notifies them. The bell also hides notifications about applications the user can no longer view.
- Design: [ADR 0013](docs/decisions/0013-notifications.md).

## Resetting data

Stop the app, then remove its data directory:

```sh
rm -rf .pgdata .files # dev (database and generated PDFs)
rm -rf .demo-data     # demo (database and generated PDFs)
```

## Troubleshooting

- `Run this from the OpenFlow repository root`: `cd` into the folder that contains `flake.nix`.
- `Postgres in ... is already running`: stop it with `nix develop -c scripts/dev-db.sh stop` (dev) or `nix develop -c pg_ctl -D .demo-data stop` (demo), then run the app again.
- No terminal (CI, scripts, ssh without a TTY): the apps detect this and run without the TUI; the URL and logins are printed first.
- The first run was interrupted during setup: stop the app, remove its data directory (see Resetting data) and run again.
- `Port 8000 is in use by uvicorn (process 336397). Stop it first: kill 336397`: before starting anything, the apps check the ports they serve on (8080, plus 1025 and 8025 for Mailpit; dev also 8000) and name each holder. Stop it and run the app again; the check never stops a program itself. `in use by a program of another user` means the owner is not visible to you: find it with `sudo ss -ltnp`. The database ports (dev 54329, demo 54330) are not part of this check.

## Docs

- [Blueprint](docs/blueprint.md)
- [Architecture decisions](docs/decisions/)
- [AI disclosure](AI_DISCLOSURE.md)
