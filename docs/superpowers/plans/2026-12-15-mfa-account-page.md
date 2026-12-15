# Account Security Page (MFA PR 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Everyone can turn MFA on, replace the authenticator, create new recovery codes and turn MFA off on their own account page.

**Architecture:** Each action proves the password, and a code when the account has an authenticator (step-up authentication). A new secret waits, encrypted, on the session row that started it. Every finished change deletes the user's other sessions and gives the current one a new token. The web page reuses the setup and recovery code steps of the login page.

**Tech Stack:** as in PR 1; no new dependency.

**Spec:** `docs/superpowers/specs/2026-12-15-mfa-design.md`, sections "Account security page", "Recovery codes", "Changing it" and "Audit". Its "Organization's choice" is PR 3 and not part of this plan.

## Global Constraints

- Turning on asks for the password. Replacing, creating new recovery codes and turning off ask for the password and a code. A recovery code works wherever a code is asked for.
- The password is checked before the code. Wrong passwords use the sign-in limiter with the same keys, so this page gives no extra guesses. Wrong codes use the same count and lock as sign-in; wrong codes while confirming a new authenticator do not count.
- While replacing, the old authenticator works until the new one is confirmed. Replacing creates new recovery codes; creating new ones invalidates all old ones.
- A started setup lasts 15 minutes and belongs to one session.
- Every change deletes the user's other sessions and open login challenge, and gives the current session a new token. `expires_at` does not change.
- A session is second-factor verified after a code, a recovery code or a confirmed authenticator. Turning MFA off clears that.
- The server refuses to turn MFA off for a user who must use it: `settings.mfa_required and grants_require_mfa(principal.grants)`.
- Passwords, codes, secrets and recovery codes never reach logs, audit data, error details, browser storage or the query cache. Every `/api/auth/mfa*` answer carries `Cache-Control: no-store`.
- Project rules in `CLAUDE.md` apply. Commits: subject and body lines up to 72 characters, only a `Co-Authored-By` trailer, no session link.
- Never start or stop a database. One test suite at a time.

Commands, from `server/`: `nix develop .. -c uv run pytest <paths> -q`, `uv run ruff format .`, `uv run ruff check .`, `uv run pyright`. From `web/`: `nix develop .. -c npm test`, `npm run lint`, `npm run typecheck`.

## Review Focus

1. **Going to the page right after signing in with a code:** that code is already used, so it is refused and counts as one wrong guess. The message has to say to wait for the next code. (Task 4)
2. **The page polls notifications while the token changes:** a background request with the old token gets 401. The user must stay signed in and on the page. (Task 4)
3. **Two browsers change MFA at once:** one change wins, the other browser is signed out or gets a retryable error. Never two sets of valid recovery codes. (Task 3)
4. **A setup is started with the password only, then an authenticator appears by another way:** confirming must not replace it without a code from it. (Task 3)
5. **A setup is left open for more than 15 minutes:** the page returns to its start with the reason, and the old authenticator still works. (Tasks 3 and 4)

---

### Task 1: Share the second-factor check

Refactoring only: no test changes its assertions.

**Files:**
- Modify: `server/openflow/services/mfa.py`, `server/openflow/services/auth.py`

**Interfaces, produced:**
- `services/mfa.py`: `async def check_second_factor(session: AsyncSession, *, org_id: UUID, user_id: UUID, credential: mfa_repository.Credential, code: str, cipher: SecretCipher) -> SecondFactor | AppError`. Takes the locked credential. Raises `AUTH_MFA_LOCKED` with `Retry-After`; returns `AUTH_MFA_INVALID_CODE` after counting the guess; on success stores the time step or spends the recovery code and returns `"totp"` or `"recovery_code"`.
- `services/auth.py`: `def reserve_attempt(limiter: LoginRateLimiter, keys: list[str]) -> None` raises `AUTH_TOO_MANY_ATTEMPTS` with `Retry-After`.

- [ ] **Step 1: Run** `tests/test_mfa_sign_in.py tests/test_mfa_reset.py tests/test_auth.py`. Expected: all pass (the baseline).
- [ ] **Step 2: Extract both.** `verify_code` keeps its order: lock the credential, read the challenge again, check the factor, use up the challenge, open the session. `login` calls `reserve_attempt`.
- [ ] **Step 3: Run the same tests.** Expected: the same number pass.
- [ ] **Step 4: Commit** `refactor(auth): share the second-factor check`

---

### Task 2: Where a started setup waits

**Files:**
- Create: `server/alembic/versions/0008_mfa_account_page.py`
- Modify: `server/openflow/models/session.py`, `server/openflow/repositories/sessions.py`, `server/openflow/repositories/mfa.py`
- Test: `server/tests/test_rls.py`

**Interfaces, produced:**
- Columns on `sessions`: `pending_mfa_secret bytea`, `pending_mfa_replaces boolean`, `pending_mfa_expires_at timestamptz`, with `CHECK` `sessions_pending_mfa_complete`: all three set or all three NULL.
- `GRANT DELETE ON mfa_credentials, mfa_recovery_codes TO openflow_app`; the downgrade revokes it and drops the columns.
- `repositories/sessions.py`:
  - `@dataclass PendingSetup: secret: bytes; replaces: bool`
  - `store_pending_setup(session, token_hash: bytes, *, secret: bytes, replaces: bool, lifetime_minutes: int) -> None` (a second start replaces the first)
  - `lock_pending_setup(session, token_hash: bytes) -> PendingSetup | None` (`FOR UPDATE`; None when missing or expired, by `clock_timestamp()`)
  - `rotate_session(session, *, user_id: UUID, token_hash: bytes, new_token_hash: bytes, mfa_verified: bool) -> bool`: new hash, `mfa_verified_at` set to now or NULL, pending columns cleared; False when the session is gone
  - `delete_other_sessions(session, *, user_id: UUID, keep_token_hash: bytes) -> None`
- `repositories/mfa.py`: `replace_secret(session, user_id: UUID, *, secret: bytes, last_time_step: int) -> None` also clears the wrong guesses and the lock.

- [ ] **Step 1: Write the failing tests** in `test_rls.py`: `NO_DELETE_TABLES` loses both MFA tables, so the existing parametrized test proves that a delete under another org's context removes nothing. Replace `test_app_role_cannot_delete_mfa_records` with `test_app_role_deletes_mfa_records_of_its_own_org_only`. Add `test_pending_setup_is_complete_or_absent`: setting only one of the three columns violates `sessions_pending_mfa_complete`.
- [ ] **Step 2: Run them.** Expected: FAIL (permission denied, missing column).
- [ ] **Step 3: Implement.** Every query filters on `user_id` or the token hash, because row-level security only separates organizations.
- [ ] **Step 4: Run** `tests/test_rls.py`, and from `server/` the migration test that covers upgrade and downgrade, if one exists (`grep -rn downgrade tests`). Expected: pass.
- [ ] **Step 5: Commit** `feat(db): keep a started MFA setup on its session`

---

### Task 3: The account routes

**Files:**
- Create: `server/openflow/services/mfa_account.py`, `server/tests/test_mfa_account.py`, `server/tests/mfa_helpers.py`
- Modify: `server/openflow/api/routers/mfa.py`, `server/openflow/schemas/auth.py`, `server/openflow/core/error_catalog.py`, `server/openflow/core/no_store.py`, `server/tests/test_mfa_sign_in.py` and `server/tests/test_mfa_reset.py` (shared helpers move to `mfa_helpers.py`, assertions unchanged)

**Interfaces:**
- Consumes: everything Tasks 1 and 2 produce; `failure_keys`, `verify_or_dummy` (run in the thread pool); `start_session`'s cookie attributes.
- Produces, all under `/api/auth/mfa`, all `authenticated()`:

| Route | Body | Answer |
|---|---|---|
| `GET ""` | - | `{enabled: bool, required: bool, recovery_codes_left: int}` |
| `POST /enrollment` | `{password, code?}` | `{secret, qr_data_uri}` |
| `POST /enrollment/confirm` | `{code}` | `{recovery_codes}` and a new session cookie |
| `POST /recovery-codes` | `{password, code}` | `{recovery_codes}` and a new session cookie |
| `POST /disable` | `{password, code}` | 204 and a new session cookie |

- New errors, all kind `conflict`, 409, area `auth`:
  - `auth.mfa_enrollment_expired`, "This setup timed out, start again": no pending setup, expired, or `replaces` does not match whether a credential exists now.
  - `auth.mfa_state_changed`, "Your sign-in settings have changed, reload the page": a code is needed and missing, or there is no authenticator to act on.
  - `auth.mfa_required`, "Your role needs multi-factor sign-in": turning off while it is required.
- Audit actions: `auth.mfa_enabled` (exists), `auth.mfa_replaced`, `auth.recovery_codes_created`, `auth.mfa_disabled`; `data` is `{"second_factor": ...}` for the step-up that allowed it, and empty for enabling.

Order inside a change, fixed because of locks: password (no row locks of its own) → credential `FOR UPDATE` → delete the open login challenge → check again whether a credential exists → write → `delete_other_sessions` → `rotate_session` → audit. Deleting the challenge waits for a sign-in setup that holds it. Two browsers can still deadlock on each other's session row; Postgres then ends one, which the error handler already answers as a retryable error.

- [ ] **Step 1: Write the failing tests** in `test_mfa_account.py`, with the frozen clock and code helpers of `test_mfa_sign_in.py`:

```python
async def test_status(...): an evaluator gets enabled False, required False, 0 left; an enrolled owner True, True, 10; after signing in with a recovery code, 9
async def test_turn_on(...): evaluator: start with the password, confirm with a code → 10 codes; the next sign-in asks for a code; audit auth.mfa_enabled
async def test_turn_on_needs_the_right_password(...): 401 auth.invalid_credentials, no pending setup stored
async def test_wrong_passwords_share_the_sign_in_limit(...): 5 wrong here → 429 with Retry-After here and at /api/auth/login for the same email
async def test_wrong_code_while_confirming_is_not_counted(...): 401, failed_attempts stays 0, the right code still works afterwards
async def test_replace(...): the old code works at sign-in until confirm; afterwards only the new one; old recovery codes fail, the 10 new ones work; audit auth.mfa_replaced
async def test_replace_needs_a_code(...): without code 409 auth.mfa_state_changed; a wrong one 401 and failed_attempts 1; five wrong ones lock this page and the sign-in
async def test_setup_expires(...): pending_mfa_expires_at in the past → 409 auth.mfa_enrollment_expired, old authenticator still works
async def test_setup_belongs_to_its_session(...): started in one browser, confirmed in another → 409
async def test_password_only_setup_never_replaces_an_authenticator(...): start without an authenticator, insert a credential by SQL, confirm → 409 and the inserted secret is unchanged
async def test_new_recovery_codes(...): old ones fail, new ones work, exactly 10 rows; a recovery code is accepted as the code
async def test_turn_off(...): evaluator: 204, no credential and no recovery codes left, mfa_verified_at NULL, the next sign-in needs only the password
async def test_turn_off_is_refused_when_required(...): owner with mfa_required True → 409 auth.mfa_required, nothing deleted, no code spent; with mfa_required False → 204
@pytest.mark.parametrize("change", ["enable", "replace", "recovery-codes", "disable"])
async def test_every_change_rotates_the_session(change, ...): the old cookie value gets 401, the new one 200, a second browser gets 401, expires_at is unchanged
async def test_used_code_is_refused(...): the code that signed in fails as step-up code
async def test_two_browsers_at_once(...): two simultaneous recovery-codes requests from two sessions: at most one 200, exactly 10 unused codes, and they are the winner's
async def test_other_users_are_untouched(...): a colleague's credential, codes and session survive every change
async def test_answers_hold_no_secrets_and_are_not_cached(...): no-store on all five routes, also on errors; audit_log and captured logs hold no password, code, secret or recovery code
```

- [ ] **Step 2: Run them.** Expected: FAIL with 404.
- [ ] **Step 3: Implement** `services/mfa_account.py`: `status`, `start_enrollment`, `confirm_enrollment`, `create_recovery_codes`, `turn_off`, and one shared `step_up(...) -> SecondFactor | AppError` for password plus code. Refuse `auth.mfa_required` before the step-up, so that no code is spent. Returned errors go out through `respond(...)`, so that the wrong-guess count is kept. `SIGN_IN_PATHS` gains the new paths.
- [ ] **Step 4: Run the full server suite, ruff and pyright.** Expected: all pass, the route coverage test included.
- [ ] **Step 5: Mutation check:** remove in turn the `replaces` comparison, `delete_other_sessions`, the `mfa_required` refusal and one `user_id` filter; a named test must fail each time. Restore.
- [ ] **Step 6: Commit** `feat(auth): let users manage their own MFA`

---

### Task 4: The page

**Files:**
- Create: `web/src/features/account/AccountSecurityPage.tsx`, `StepUpForm.tsx`, `accountApi.ts`, `AccountSecurityPage.test.tsx`
- Modify: `web/src/features/auth/MfaSetupStep.tsx` and `RecoveryCodesStep.tsx` (used by both pages), `signInErrors.ts`, `LoginPage.tsx`, `web/src/lib/errorCodes.ts`, `web/src/routes/router.tsx`, `web/src/routes/AppShell.tsx`
- Test: also `LoginMfa.test.tsx`, `AppShell.test.tsx`, `signInErrors.test.ts`

**Interfaces, produced:**
- Route `/account`; in the header the user's name and email become a link to it.
- `MfaSetupStep` takes `confirm: (code: string) => Promise<void>` and `backLabel: string` in place of `onConfirmed`; `LoginPage` passes its own.
- `accountApi.ts`: `MFA_STATUS_KEY = ["mfa-status"]`, `fetchMfaStatus`, `startEnrollment`, `confirmEnrollment`, `createRecoveryCodes`, `turnOff`, each checked with zod. The QR source keeps the image data URI rule of `authApi.ts`.

```
 Account security
 ┌────────────────────────────────────────────────┐
 │ Multi-factor sign-in: on                       │
 │ 9 recovery codes left                          │
 │ [ Replace authenticator ] [ New recovery codes ]│
 │ Your role needs this, so it can't be turned off.│   or [ Turn off ]
 └────────────────────────────────────────────────┘
```

Copy:
- Off: "Multi-factor sign-in: off", "Sign in with your password and a code from your phone.", button "Turn on".
- Step-up fields "Password" and "Code from your app or a recovery code", buttons "Continue" and "Cancel". Turning off says "You will sign in with your password only." Every step-up says "Your other devices will be signed out."
- Wrong password: "Wrong password." Used or wrong code: "That code did not work. Check that your phone's clock is right, and try the newest code. A code you just signed in with can't be used again."
- Expired setup: "The setup timed out. Start again."
- 3 or fewer codes left: "Create new ones before you run out."

- [ ] **Step 1: Write the failing tests**
  - The header link leads to the page; the page shows the three states: off, on, on and required (reason shown, no Turn off button).
  - Turn on: password → QR code and key → code → recovery codes → Continue → "on", 10 left.
  - Replace and new recovery codes send password and code; turning off shows its sentence and ends on "off".
  - Each error above, plus locked with minutes and too many attempts. A wrong password or code keeps the form; the code field is emptied and focused.
  - `auth.mfa_enrollment_expired` returns to the overview with the reason. `auth.mfa_state_changed` reloads the status.
  - Submitting twice quickly sends one request. Cancel and Back are off while a request runs.
  - A notifications request that answers 401 during a change leaves the user on the page, signed in.
  - Leaving and returning shows the overview, never an earlier secret or code. Nothing secret is in the query cache, `localStorage` or `sessionStorage`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** The step lives in component state, requests run through `useSingleFlight`, and the status is fetched again after every change. Plain shared styling; the design phase comes later.
- [ ] **Step 4: Run the web tests twice, lint and typecheck.** Expected: all pass.
- [ ] **Step 5: Commit** `feat(web): add the account security page`

---

### Task 5: Docs

**Files:**
- Modify: `docs/decisions/0015-multi-factor-sign-in.md`, `README.md`, `AI_DISCLOSURE.md`

- [ ] **Step 1: ADR 0015:** the page, the step-up rule, where a started setup waits and why, that the app role may now delete MFA rows, and the rotation. Remove the consequence that codes nobody saw need the reset command.
- [ ] **Step 2: README:** what people can do on the page, and that `reset-mfa` is only for a lost phone without recovery codes.
- [ ] **Step 3: AI_DISCLOSURE.md:** one row (date, link, work).
- [ ] **Step 4: Check** every route, command and setting named against the code.
- [ ] **Step 5: Commit** `docs: explain the account security page`

---

## Final verification

- [ ] `nix flake check --keep-going --print-build-logs --max-jobs 1` → "all checks passed!"
- [ ] `spec-reviewer` on the whole branch against the spec and this plan.

**The owner checks in the browser**, with a phone and the database from `scripts/dev-db.sh` stopped:

1. `env MFA_REQUIRED=true nix run .#dev`, then open http://localhost:5173
2. As `evaluator@demo-a.test`: click the name in the header, turn MFA on, sign out and in with a code, then turn it off.
3. As `recruiter@demo-a.test`: Turn off is missing, with the reason. Replace the authenticator, then create new recovery codes.
4. With the same user signed in in a second browser: a change signs that one out.
5. Narrow the window on each step.
