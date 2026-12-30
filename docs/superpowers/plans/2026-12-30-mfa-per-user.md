# MFA per User Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Admins decide per user whether MFA is required and can reset a lost authenticator, and the first owner of a new organization is asked about their own account.

**Architecture:** `users` gets a setting (`roles`, `required`, `not_required`) and a mark for "still to be asked". One function in `core/mfa_policy.py` decides from setting and grants whether MFA is required, and every place that asks this today uses it. "Reset MFA" is one more action in `services/user_changes.py` and shares its deletes with the `reset-mfa` command. The first owner's question is a login challenge with the new purpose `mfa_choice`, so no session exists before the answer.

**Tech Stack:** Postgres 18, Alembic, SQLAlchemy async, FastAPI, React 19, TanStack Query, zod, Vitest. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-15-user-management-design.md`, "MFA per user". This is pull request 3 of "Delivery".

## Global Constraints

- **Follow the roles** (`roles`) is the default, for existing users too: required while the user holds a permission in `MFA_REQUIRED_PERMISSIONS`. `required` and `not_required` hold whatever the roles are.
- `MFA_REQUIRED=false` turns every requirement off. An existing authenticator is asked for in every case.
- The setting is read on every request, never cached. A change applies from the user's next request.
- The setting and "Reset MFA" need `role.manage`, the admin's own password, and privileges that cover the user's. Creating a user with a setting other than `roles` needs `role.manage` besides `user.invite`.
- Nobody changes their own setting or resets their own MFA (owner's decision, 2026-12-30).
- "Not required" leaves an existing authenticator in place.
- The first owner is asked once, with nothing preselected, before any session exists. Until the answer, `roles` applies.
- Every write is audited in the same transaction, with the setting before and after. No secret or code in audit, logs, errors or caches.
- Lock order for "Reset MFA": organization, user, sessions, MFA credential, login challenge, sessions again (reason in Task 3).
- Every change of access is tested on the affected user's open page or session too: idle and on the next request.
- Screens stay plain and use the shared components.

## Security principles

| Principle | How |
|---|---|
| Least privilege | Default follows the roles; a change applies on the next request |
| Need to know | The setting is visible only with `user.view`, like the MFA state today |
| Separation of duties | Nobody loosens or resets their own MFA; the one exception is the first owner's answer, given once |
| Zero trust | The server repeats every rule the form shows; the answer needs a live login challenge |
| RBAC, JIT, MFA | Privileged roles require MFA unless an admin decides otherwise, which the audit log shows. Just-in-time access is a later piece |

## Review Focus

1. A user signed in with a password only is switched to Required: their next request is refused, their open page leads to sign-in, and signing in again leads to the setup (Task 1).
2. An admin saves a form that was opened before another admin changed the MFA setting: nothing is overwritten (Task 2).
3. "Reset MFA" meets the same user replacing their authenticator: both requests finish and no authenticator or session is left (Task 3).
4. The first owner closes the page at the question, or answers in two tabs: the question returns until one answer is stored, and the second tab changes nothing (Task 4).
5. The installation runs with `MFA_REQUIRED=false`: the forms say that the setting has no effect, and the first owner is not asked (Tasks 4 and 6).

---

### Task 1: The setting and what it means

**Files:**
- Create: `server/alembic/versions/0011_mfa_per_user.py`, `server/tests/test_mfa_per_user.py`
- Modify (`server/openflow/`): `models/user.py`, `models/mfa.py`, `core/mfa_policy.py`, `core/authz.py`, `core/error_catalog.py`, `repositories/users.py`, `repositories/roles.py`, `services/auth.py`, `services/mfa_account.py`, `services/users.py`
- Test: `server/tests/test_mfa_policy.py`, `test_users_schema.py`, `test_authz.py`

**Interfaces:**
- Produces:
  - `users.mfa_policy text NOT NULL DEFAULT 'roles'`, constraint `users_mfa_policy_valid`; `users.mfa_choice_pending boolean NOT NULL DEFAULT false`; challenge purpose `mfa_choice`.
  - `core/mfa_policy.py`: `MfaPolicy = Literal["roles", "required", "not_required"]`; `requires_mfa(policy: MfaPolicy, grants: Mapping[str, Scope]) -> bool`.
  - `Principal.mfa_policy: MfaPolicy = "roles"`, filled by `load_principal`; `Principal.requires_mfa() -> bool`.
  - `repositories/users.py`: `MfaSettings(policy, choice_pending)`, `get_mfa_settings(session, user_id) -> MfaSettings`, `set_mfa_policy(session, user_id, policy) -> None`, which also clears `mfa_choice_pending`.
  - `UserAccess.mfa_policy`.

- [ ] **Step 1: Write the failing tests**

- `requires_mfa`: all six combinations of the three settings with privileged grants (`user.view`) and plain ones (`job.view`). `roles` gives True and False, `required` True twice, `not_required` False twice.
- Migration: an existing user has `roles` and is not pending; `users_mfa_policy_valid` refuses `sometimes`; a challenge with `mfa_choice` can be stored. Downgrade with such a challenge present succeeds, and upgrade works again.
- `test_required_applies_to_the_next_request`: an evaluator with a password-only session gets 200 from `/api/auth/me`; after `set_mfa_policy(..., "required")` the same cookie gets 401 `auth.not_authenticated`, and signing in answers `mfa_setup`.
- `test_not_required_lets_an_owner_in_with_a_password`: sign-in answers `signed_in`, and the session is accepted.
- `test_not_required_still_asks_for_an_existing_authenticator`: sign-in answers `mfa_code`.
- Account page: `required` in `GET /api/auth/mfa` follows the setting; an evaluator set to Required gets 409 `auth.mfa_required` from `/disable`, and an owner set to Not required turns MFA off.
- List: `mfa` is `required` for an evaluator set to Required and `off` for an owner set to Not required without an authenticator.
- Each requirement test once more with `mfa_required=False`: nobody is refused or sent to the setup.

- [ ] **Step 2: Run them and see them fail**

Run in `server/`: `nix develop .. -c uv run pytest tests/test_mfa_policy.py tests/test_mfa_per_user.py tests/test_users_schema.py tests/test_authz.py -q`
Expected: FAIL, `requires_mfa` cannot be imported.

- [ ] **Step 3: Implement**

`grants_require_mfa` stays as the helper of `requires_mfa` and is called nowhere else but for roles (Task 2). The callers to change: `get_principal`, `start_second_step`, `account_for` and `mfa_state`. The text of `auth.mfa_required` becomes "Your account needs multi-factor sign-in". Downgrade deletes `mfa_choice` challenges before it restores the old constraint, with `without_forced_rls` as in `0010_users.py`.

- [ ] **Step 4: Run the whole server suite, `ruff check`, `ruff format --check` and `pyright`**

Expected: all pass.

- [ ] **Step 5: Commit** `feat(auth): store per user whether MFA is required`

### Task 2: Choosing the setting when creating and editing

**Files:**
- Modify (`server/openflow/`): `schemas/users.py`, `services/user_changes.py`, `services/users.py`, `repositories/users.py`, `api/routers/users.py`
- Test: `server/tests/test_users.py`, `test_mfa_per_user.py`

**Interfaces:**
- Consumes: Task 1.
- Produces:
  - `UserCreate.mfa_policy: MfaPolicy = "roles"`. `UserUpdate.mfa_policy` and `UserUpdate.expected_mfa_policy`, both without a default.
  - `ManagedUserOut.mfa_policy`. `RoleOptionOut.requires_mfa: bool`. `UserFormOptionsOut.mfa_enforced: bool` (the `MFA_REQUIRED` setting).
  - Audit data of `user.created` and `user.updated`: `mfa_policy_before` (null for a creation) and `mfa_policy_after`; `changed` can contain `mfa_policy`.

- [ ] **Step 1: Write the failing tests**

- Creating with `required` stores it, and the answer shows it. Without the field, `roles` is stored.
- A caller with `user.invite` but not `role.manage` creates with `roles` (201) and is refused with `required` and with `not_required`: 403 `authz.missing_permission`, `details.permission` is `role.manage`, and no user is stored.
- Editing changes the setting, and audit holds both values. An unknown value is 422.
- A stale `expected_mfa_policy` answers 409 `user.changed` and stores nothing.
- One's own setting: 409 `user.own_account`. Saving one's own name with the setting unchanged works.
- An HR Admin cannot change an Owner's setting: 403 `user.not_manageable`.
- Saving a pending first owner without touching the setting leaves `mfa_choice_pending` true; changing it clears the mark.
- `form-options`: `requires_mfa` is true for `owner`, `hr_admin` and `recruiter` and false for the other three; `mfa_enforced` follows the setting.

- [ ] **Step 2: Run them and see them fail**

Run: `nix develop .. -c uv run pytest tests/test_users.py tests/test_mfa_per_user.py -q`
Expected: FAIL, `mfa_policy` is missing in the answers.

- [ ] **Step 3: Implement**

In `update_user`, compare the expected setting next to the expected roles, before the own-account check. Call `set_mfa_policy` only when the value changes.

- [ ] **Step 4: Run the whole server suite, ruff and pyright.** Expected: all pass.

- [ ] **Step 5: Commit** `feat(users): choose per user whether MFA is required`

### Task 3: Reset MFA

**Files:**
- Modify (`server/openflow/`): `services/mfa.py`, `services/user_changes.py`, `api/routers/users.py`
- Modify: `CLAUDE.md` (lock order)
- Test: `server/tests/test_mfa_reset.py`, `test_users.py`

**Interfaces:**
- Produces:
  - `services/mfa.py`: `remove_mfa(session: AsyncSession, user_id: UUID) -> None`, used by `reset` (command line) and by the page.
  - `user_changes.reset_mfa(session, principal, user_id, check) -> None`.
  - `POST /api/users/{user_id}/reset-mfa` with `PasswordStepUpRequest`, needs `role.manage`, answers 204.
  - Audit `auth.mfa_reset` with the admin as actor and `{"via": "admin"}`; the command keeps `{"via": "cli"}`.

`remove_mfa` deletes in this order, and its docstring says why:

1. The user's sessions. An account-page request holds its session row before it asks for the credential, so waiting for it here, with no credential locked, cannot block it.
2. Lock the credential. A `/verify` that holds it finishes first.
3. The login challenge. This waits for a `/setup` that holds it.
4. Recovery codes and the credential.
5. The sessions again: a `/verify` or `/setup` from steps 2 and 3 may have opened one.

- [ ] **Step 1: Write the failing tests**

- A reset removes the authenticator, recovery codes, challenge and all sessions of that user and of nobody else. The setting stays. The next sign-in answers `mfa_setup` for someone who needs MFA and `signed_in` for someone who does not.
- The user's open session gets 401 on its next request.
- Refusals that change nothing: one's own account, an Owner by an HR Admin, a user of another organization (404), a wrong admin password, a caller without `role.manage`.
- A user without an authenticator: 204, sessions stay, no audit row. An inactive user with one is reset and stays inactive.
- `test_reset_meets_a_replacement`, for the page and for the command: pause `/enrollment/confirm` with `pause_after` on `lock_pending_setup`, start the reset, see it `blocked`, resume. The confirmation answers 200, the reset succeeds, and neither an authenticator nor a session is left. This must fail with the old order (credential first).
- The existing test in which a reset waits for a `/verify` passes for both ways.

- [ ] **Step 2: Run them and see them fail**

Run: `nix develop .. -c uv run pytest tests/test_mfa_reset.py tests/test_users.py -q`
Expected: FAIL, 404 for the new route, and `test_reset_meets_a_replacement` ends in a deadlock error for the command.

- [ ] **Step 3: Implement**

The page's action starts with `start_action_on_another_user`. Update the lock order note in `CLAUDE.md`. One case stays: the user has a second session and changes their MFA at the same moment. Postgres then ends one request with the retryable 503, as for a deactivation (ADR 0017).

- [ ] **Step 4: Run the whole server suite, ruff and pyright.** Expected: all pass.

- [ ] **Step 5: Commit** `feat(users): reset a user's MFA from the page`

### Task 4: The first owner's question, server

**Files:**
- Create: `server/openflow/services/mfa_choice.py`, `server/tests/test_mfa_choice.py`
- Modify (`server/openflow/`): `services/orgs.py`, `services/auth.py`, `services/login_challenge.py`, `schemas/auth.py`, `api/routers/auth.py`, `core/no_store.py`, `repositories/users.py`
- Modify: `server/tests/conftest.py` (the shared organizations count as answered, so that existing tests keep their meaning)

**Interfaces:**
- Produces:
  - `create_org` marks its owner `mfa_choice_pending`.
  - Sign-in and `/new-password` can answer `{"status": "mfa_choice"}`.
  - `POST /api/auth/mfa-choice` with `{"required": bool}`, strict, no default; answers like `/login`.
  - `mfa_choice.choose_mfa(session, token, required, *, cipher, ttl_hours, mfa_required) -> LoginResult | ChallengeIssued`.
  - Audit `user.mfa_policy_chosen` with `mfa_policy_before` and `mfa_policy_after`.

In `start_second_step` the order is: an existing authenticator asks for a code; then, with `MFA_REQUIRED` on and the mark set, the question (15 minutes); then the requirement. `choose_mfa` locks the user, then the challenge, reads the mark again and answers `auth.login_challenge_invalid` when it is gone.

- [ ] **Step 1: Write the failing tests**

- The first sign-in after `create_org` answers `mfa_choice` and sets no session cookie; `/api/auth/me` stays 401.
- `required: true` stores `required` and answers `mfa_setup`. `required: false` stores `not_required` and answers `signed_in`. Both clear the mark, and the next sign-in does not ask.
- Closing the page: a new sign-in asks again. Two answers for one challenge: the second is refused and changes nothing. Two at once: one is stored.
- An admin who changes the setting while the question is open: the answer is refused, and the admin's value stays.
- No cookie, an expired challenge, and a challenge of another purpose are refused. `{}` and `{"required": "yes"}` are 422.
- A created user, a user from before the migration, and any owner with `MFA_REQUIRED=false` are not asked. After the setting is turned on, that owner is asked.
- The answer is audited with the owner as actor and sent with `Cache-Control: no-store`.

- [ ] **Step 2: Run them and see them fail**

Run: `nix develop .. -c uv run pytest tests/test_mfa_choice.py -q`
Expected: FAIL, sign-in answers `mfa_setup`.

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run the whole server suite, ruff and pyright.** Expected: all pass, `test_route_coverage.py` included.

- [ ] **Step 5: Commit** `feat(auth): ask the first owner whether MFA is required`

### Task 5: The first owner's question, sign-in page

**Files:**
- Create: `web/src/features/auth/MfaChoiceStep.tsx`, `MfaChoice.test.tsx`
- Modify: `web/src/features/auth/authApi.ts`, `LoginPage.tsx`, `signInErrors.ts`

**Interfaces:**
- Consumes: Task 4.
- Produces: `chooseMfa(required: boolean): Promise<SignInResult>`; the step kind `mfa-choice`.

Copy: heading "Protect your account"; text "You can change access and export personal data. Should signing in to your account need a code from your phone?"; radio buttons "Require a code" ("A stolen password alone does not open your account.") and "Do not require it" ("You can still turn it on later on your account page."); note "Afterwards, only another administrator can change this."; buttons "Continue" and "Back to sign in".

- [ ] **Step 1: Write the failing tests**

- Neither radio button is selected. "Continue" without a choice shows "Choose one of the two." and sends nothing.
- "Require a code" sends `{"required": true}` and leads to the setup step. "Do not require it" sends `false` and opens the app at `?next=`.
- The heading gets the focus. A double click sends once. An expired challenge returns to the password step with its reason; a network error keeps the choice.
- A user switch in the tour that meets `mfa_choice` ends in `FurtherStepNeededError`.

- [ ] **Step 2: Run them and see them fail**

Run in `web/`: `nix develop .. -c npx vitest run src/features/auth`
Expected: FAIL, `mfa_choice` does not match the schema.

- [ ] **Step 3: Implement**, with `NewPasswordStep.tsx` as the pattern for focus, `useSingleFlight` and errors.

- [ ] **Step 4: Run `npm test`, `npm run typecheck`, `npm run lint` and `npx prettier --check src`.** Expected: all pass.

- [ ] **Step 5: Commit** `feat(web): ask the first owner about MFA at sign-in`

### Task 6: The setting and Reset MFA on the user pages

**Files:**
- Create: `web/src/features/users/MfaFields.tsx`
- Modify: `web/src/features/users/usersApi.ts`, `userForm.ts`, `userErrors.ts`, `userTestKit.ts`, `CreateUserPage.tsx`, `EditUserPage.tsx`, `web/src/features/account/AccountSecurityPage.tsx`
- Test: `CreateUserPage.test.tsx`, `EditUserPage.test.tsx`, `UsersPage.test.tsx`, `userForm.test.ts`, `AccountSecurityPage.test.tsx`

**Interfaces:**
- Consumes: Tasks 2 and 3.
- Produces: `UserFormValues.mfaPolicy: MfaPolicy`; `MfaFields({ options, roleKeys, value, own, onChange })`; `resetMfa(userId, password): Promise<void>`; `updateUser` also takes the setting the form was opened with.

Copy: legend "MFA"; "Follow the roles (now: required)" or "(now: not required)", which changes with the ticked roles; "Required"; "Not required". With `mfa_enforced` false: "This installation does not require MFA, so this setting has no effect." On one's own account: "Someone else has to change your MFA setting." For "Not required" on a user with an authenticator: "Their authenticator stays on until they turn it off." Reset: button "Reset MFA"; title "Reset MFA for {username}"; explanation "Removes their authenticator and recovery codes and signs them out everywhere. If they need MFA, they set it up at the next sign-in."; notice "MFA reset."

- [ ] **Step 1: Write the failing tests**

- Create: step 2 is now called "Setup" and holds roles and MFA. "Follow the roles" is preselected; ticking Recruiter changes "(now: not required)" to "(now: required)". The confirm step shows "MFA" with the choice. The request carries `mfa_policy`. Without `role.manage` the choice is not shown and `roles` is sent.
- Edit: the form opens with the stored setting and sends it with `expected_mfa_policy`. After `user.changed` the form holds the new value, and the message says "Check the roles and the MFA setting and save again."
- One's own setting is disabled with its reason.
- "Reset MFA" appears only for someone else with `mfa` equal to `on` and with `role.manage`. After it, the list shows the reloaded state and the button is gone.
- The notes for `mfa_enforced: false` and for an existing authenticator appear exactly when they apply.
- Account page: "Your account needs this, so it can't be turned off."

- [ ] **Step 2: Run them and see them fail**

Run: `nix develop .. -c npx vitest run src/features/users src/features/account`
Expected: FAIL, there is no "MFA" group.

- [ ] **Step 3: Implement.** `EditUserPage.tsx` is over 400 lines: move `ActionButtons` and `ACTIONS` to `UserActions.tsx`.

- [ ] **Step 4: Run `npm test`, `npm run typecheck`, `npm run lint` and `npx prettier --check src`.** Expected: all pass.

- [ ] **Step 5: Commit** `feat(web): set and reset MFA on the user pages`

### Task 7: Documents and the full check

**Files:**
- Create: `docs/decisions/0018-mfa-per-user.md`
- Modify: `docs/decisions/0015-multi-factor-sign-in.md` and `0017-user-management.md` (pointers to 0018), `README.md` ("Users", "Multi-factor sign-in"), `CLAUDE.md`, `AI_DISCLOSURE.md`

- [ ] **Step 1: Write them.** ADR 0018 covers the setting, the question, the reset with its lock order, who may do what, the rejected alternatives from the spec, and these consequences: "Not required" on a privileged user leaves only the password; whoever knows a password can set up their own phone after a reset; a single owner cannot change their answer; going back to `0010` forgets every setting, so "Required" users with plain roles are no longer asked to set MFA up.
- [ ] **Step 2: Run** `nix flake check --keep-going --print-build-logs --max-jobs 1`. Expected: `all checks passed!`
- [ ] **Step 3: Run the `spec-reviewer` on the branch** against this plan and the spec, and fix blocking gaps.
- [ ] **Step 4: Commit** `docs: record MFA per user`

## Owner's browser checks

With `env MFA_REQUIRED=true nix run .#dev`:

1. Create a new organization with `openflow create-org` (existing users are never asked; the exact command comes with the handover). Its owner's first sign-in asks the question with nothing selected. Close the page and sign in again: it asks again. Choose "Require a code" and set up the app.
2. Create an evaluator with "Required": their first sign-in leads to choosing a password, then to the setup.
3. While a user without an authenticator has a window open, set them to "Required": the window goes to sign-in within about 5 seconds.
4. "Reset MFA" on a user with an authenticator: their window goes to sign-in, and the next sign-in leads to the setup.
5. Your own Edit page shows the MFA setting disabled, and no "Reset MFA".

With plain `nix run .#dev`: no question at sign-in, and the forms say that the setting has no effect.
