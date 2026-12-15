# Usernames Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Staff sign in with a username, and their email address becomes optional contact information.

**Architecture:** `users` gets a required, installation-wide unique `username`. Existing users get their email address as username, so what they type does not change. Sign-in, the command line, the `me` answer and the web page switch from email to username in one pull request. This is the first of the three in the design.

**Tech Stack:** Postgres 18 (`citext`), Alembic, SQLAlchemy async, FastAPI, Typer, React 19, zod, Vitest. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-15-user-management-design.md`, sections "Usernames" and "Delivery".

## Global Constraints

- A new username has 3 to 64 characters: ASCII letters, digits, `.`, `_`, `-`, `@`. Surrounding spaces are dropped. Upper and lower case count as the same.
- The format applies to names chosen from now on. Email addresses carried over may contain other characters (`a+b@x.test`) and must keep working, so neither the database nor the sign-in checks the format.
- Unique in the whole installation, constraint name `users_username_key`.
- `email` is optional, no longer unique, and never used for signing in.
- A wrong username and a wrong password give the same answer, at the same speed.
- Candidates' email addresses are unaffected.
- `FORCE ROW LEVEL SECURITY` hides every row from the migration role: lift it for the backfill and restore it in the same transaction, as in `0005_documents.py`.
- Migration 0008 is merged and must not be edited.
- The sample accounts keep their names, for example `recruiter@demo-a.test`: existing `.demo-data` still works and the tour's steps do not change.

## Review Focus

1. Someone whose address has unusual characters or capitals (`A+b@X.test`) signs in after the upgrade with exactly what they typed before (Tasks 1 and 2).
2. `ADA`, ` ada ` and `ada` are one account and one attempt counter, so changing the case gives no extra guesses (Task 2).
3. A username used by another organization gives "already taken", not a server error (Task 1).
4. A user without an email address can sign in, set up MFA, open the account page and be reset from the command line (Task 2).
5. A phone keyboard does not capitalize or "correct" the username, and saved logins still fill in (Task 3).

---

### Task 1: The username column and creating users

**Files:**
- Create: `server/alembic/versions/0009_usernames.py`, `server/openflow/services/usernames.py`, `server/tests/test_usernames.py`
- Modify: `server/openflow/models/user.py`, `server/openflow/repositories/users.py`, `server/openflow/services/orgs.py`, `server/openflow/services/demo.py`, `server/openflow/core/error_catalog.py`, `server/openflow/cli.py` (`create-org`)
- Test: `server/tests/test_orgs.py`, `conftest.py`, `test_rls.py`, `test_authz.py`, and the other callers of `insert_user` and `create_org`

**Interfaces:**
- Produces:
  - `usernames.normalize_username(raw: str) -> str` drops surrounding spaces and raises `user.invalid_username` for a bad format.
  - `users_repository.insert_user(session, *, org_id, username: str, display_name: str, password_hash: str, email: str | None = None) -> UUID`
  - `create_org(session, *, name, slug, owner_username: str, owner_password, owner_display_name, owner_email: str | None = None) -> CreatedOrg`
  - Errors, in the new area `user`: `user.invalid_username` (422, "Username must be 3 to 64 letters, digits or . _ - @"), `user.invalid_email` (422, "Email address is not valid") and `user.username_taken` (409, "That username is already taken"). `org.invalid_email` and `org.email_taken` are removed.
  - `UserProfile(id, username, display_name)` and `SeededUser.username` in the tests.
  - `auth_find_user(p_username citext)` with the same columns as before.

- [ ] **Step 1: Write the failing tests**

`test_usernames.py`:
- `test_accepted_usernames`: `ada`, `ben.reyes`, `A_b-1`, `ada@x.test`, 64 characters; `"  ada  "` becomes `"ada"`.
- `test_refused_usernames`: empty, `ab`, 65 characters, `a b`, `ada\n` inside the name, `a+b@x.test`, `аda` with a Cyrillic first letter. Each raises `user.invalid_username`.
- `test_backfill_uses_the_email`: sets the two users' usernames to placeholders, runs the migration's `BACKFILL_USERNAMES_SQL` as the owner role with FORCE lifted, and reads back `a+b@x.test` and `B@x.test`, in two organizations.
- `test_username_is_unique_whatever_the_case_or_organization`: `create_org` with `ADA` after `ada` exists elsewhere raises `user.username_taken` and leaves no partial organization.
- `test_two_users_may_share_an_email_or_have_none`.

In `test_orgs.py`, the create-org tests use `--owner-username`, with one test for the optional `--owner-email` and one for an invalid address.

- [ ] **Step 2: Run them and see them fail**

Run: `nix develop .. -c uv run pytest tests/test_usernames.py tests/test_orgs.py -q`
Expected: FAIL, no module `openflow.services.usernames`.

- [ ] **Step 3: Write migration `0009`**

Upgrade, in this order: add `username citext`; run `BACKFILL_USERNAMES_SQL` (`UPDATE users SET username = email`) with FORCE lifted; `SET NOT NULL`; `ADD CONSTRAINT users_username_key UNIQUE (username)`; drop `users_email_key`; `email DROP NOT NULL`; drop and recreate `auth_find_user(citext)` to match `u.username`, with owner and grants as in `0007`.

Downgrade: `UPDATE users SET email = username` with FORCE lifted, then restore the constraint, `NOT NULL` and the old function, and drop the column. What people type keeps working; contact addresses that differ are lost, which the docstring says.

- [ ] **Step 4: Implement the service, repository, errors and `create-org`**

`create-org` takes `--owner-username` (required) and `--owner-email` (optional). The display name defaults to the part of the username before `@`. `UNIQUE_CONFLICTS` maps `users_username_key`. An email address, when given, passes the check `create_org` has today. `find_login_candidate` keeps its SQL call and renames its parameter.

- [ ] **Step 5: Run the whole server suite, then the migration both ways**

Run: `nix develop .. -c uv run pytest -q`, `uv run ruff check .`, `uv run pyright`
Expected: all pass. Sign-in still posts `email` until Task 2, and `SeededUser.username` holds the same text.

Then, on `openflow_test` only: downgrade to `0008` and upgrade again, with one user present whose username differs from the email.
Expected: both succeed, and `relforcerowsecurity` is true for `users` afterwards.

- [ ] **Step 6: Commit** `feat(db): give every user a username`

### Task 2: Sign in and reset MFA with the username

**Files:**
- Modify: `server/openflow/schemas/auth.py`, `api/routers/auth.py`, `services/auth.py`, `services/login_challenge.py`, `services/mfa.py`, `services/mfa_account.py`, `core/mfa_secrets.py`, `core/error_catalog.py`, `cli.py` (`reset-mfa`)
- Test: `server/tests/test_auth.py`, `test_mfa_sign_in.py`, `test_mfa_reset.py`, `test_mfa_account.py`, `mfa_helpers.py`, `conftest.py` (`login`)

**Interfaces:**
- Consumes: `UserProfile.username`, `insert_user` (Task 1).
- Produces:
  - `POST /api/auth/login` takes `{username, password}`. `username`: spaces dropped, 1 to 320 characters, no format check.
  - `UserOut` is `{id, username, display_name}`. The email address is left out, because nothing on the page needs it.
  - `failure_keys(username, client_ip)` returns `user:<trimmed, lower case>` and `ip:<address>`.
  - `openflow reset-mfa --username <name>`.
  - `auth.invalid_credentials` says "Invalid username or password"; `auth.user_not_found` says "No user has this username".

- [ ] **Step 1: Write the failing tests**

- `test_login_username_case_insensitive`: `"  A@X.TEST "` signs in as `a@x.test`.
- `test_login_with_a_carried_over_address`: a user inserted with the username `a+b@x.test` signs in.
- `test_attempts_count_whatever_the_case`: five wrong passwords spread over `ada`, `ADA` and ` ada ` from different addresses; the sixth, for `Ada`, answers 429.
- `test_email_does_not_sign_in`: a user `ada` with the email `ada@x.test` gets 401 when using the address.
- `test_me_has_the_username_and_no_email`.
- `test_user_without_email_can_do_everything`: sign in, set up MFA, read `/api/auth/mfa`, and `reset-mfa --username`.
- `test_old_login_field_is_refused`: `{email, password}` answers 422, and the answer repeats neither value.
- The authenticator entry (`provisioning_uri`) carries the username.

- [ ] **Step 2: Run them and see them fail**

Run: `nix develop .. -c uv run pytest tests/test_auth.py tests/test_mfa_sign_in.py tests/test_mfa_reset.py tests/test_mfa_account.py -q`
Expected: the new tests FAIL with 422 (`username` is unknown) or a missing key.

- [ ] **Step 3: Implement the interfaces above**

- [ ] **Step 4: Run the whole server suite, ruff and pyright**

Expected: all pass, and `grep -rnE "profile\.email|user\.email" openflow` finds nothing.

- [ ] **Step 5: Break three rules one at a time** and see a test fail for each: the lower case in `failure_keys`, `auth_find_user` matching the email, and the email in `UserOut`.

- [ ] **Step 6: Commit** `feat(auth): sign in with a username`

### Task 3: The sign-in page, header and tour

**Files:**
- Modify: `web/src/features/auth/` (`PasswordStep.tsx`, `authApi.ts`, `signInErrors.ts`, `DevQuickLogin.tsx`, `sampleAccounts.ts`, `useSwitchUser.ts`), `web/src/features/tour/` (`TourCard.tsx`, `startTour.ts`, `useTour.ts`, `tourTestKit.tsx`), `web/src/routes/AppShell.tsx`, `web/src/features/application/fixtures.ts`
- Test: `LoginPage.test.tsx`, `LoginMfa.test.tsx`, `signInErrors.test.ts`, `useSwitchUser.test.tsx`, `AppShell.test.tsx`, `AccountSecurityPage.test.tsx`, the tour tests

**Interfaces:**
- Consumes: the login request and `me` answer of Task 2.
- Produces: `login(username, password)`, `Me.user.username`, `sampleUsername(key, org)` in place of `sampleEmail`.

- [ ] **Step 1: Change the tests first**

- The field is labelled "Username", has `type="text"`, `autocomplete="username"`, `autocapitalize="none"` and `spellcheck="false"`, and the request body is `{username, password}`.
- `ada` is accepted. Empty shows "Enter your username.".
- Wrong credentials show "Wrong username or password.".
- The header link reads `Ada (ada)`.

- [ ] **Step 2: Run them and see them fail**

Run: `nix develop .. -c npx vitest run src/features/auth src/routes src/features/tour src/features/account`
Expected: FAIL, no label "Username".

- [ ] **Step 3: Implement.** The tour step with the id `email` is about the applicant's email and stays.

- [ ] **Step 4: Run** `npm test` twice, `npm run lint`, `npm run typecheck`. Expected: all pass.

- [ ] **Step 5: Commit** `feat(web): sign in with a username`

### Task 4: Documentation and the whole build

**Files:**
- Create: `docs/decisions/0016-usernames.md` (decision, rejected alternatives, consequences, AI Assistance section)
- Modify: `README.md` (sample accounts, `reset-mfa --username`, what changes on upgrade), `docs/decisions/0015-multi-factor-sign-in.md` (the command), `AI_DISCLOSURE.md` (one row)

ADR 0016 records: unique in the installation because sign-in does not ask for the organization; existing addresses become usernames; email optional and not unique; going back to the previous version replaces contact addresses with usernames.

- [ ] **Step 1: Write the documents** and compare every command with the code.
- [ ] **Step 2: Run** `nix flake check --keep-going --print-build-logs --max-jobs 1`. Expected: `all checks passed!`
- [ ] **Step 3: Commit** `docs: explain usernames`

## Final check

One fresh `spec-reviewer` reads the whole branch with the Review Focus above.

The owner checks in the browser, with their existing database, so that the upgrade of real rows is tried too:

1. `nix develop -c scripts/dev-db.sh stop`
2. `nix run .#dev`
3. Open http://localhost:5173. The field says "Username". Sign in as `recruiter@demo-a.test` with `openflow-demo`.
4. The header shows the name and username.
5. A wrong password shows "Wrong username or password."
6. A saved login in the browser still fills in both fields.
7. Stop dev, run `nix run .#demo`, open http://localhost:8080 and start the tour. The first steps sign in and switch users as before.
