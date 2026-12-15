# Multi-factor sign-in (PR 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A password alone no longer opens an account that must use MFA: sign-in asks for an authenticator app code, or sets one up first.

**Architecture:** A correct password creates either a session or a row in `login_challenges`, never both. `services/mfa.py` turns a challenge plus a code into a session. `get_principal` refuses a session without a second factor when the user's grants require one. The login page gains three steps.

**Tech Stack:** FastAPI, SQLAlchemy async, Postgres 18 (forced RLS), PyOTP 2.12, cryptography 51 (`MultiFernet`), Segno 1.6, React 19, TanStack Query, react-hook-form, zod.

**Spec:** `docs/superpowers/specs/2026-12-15-mfa-design.md`. This plan covers PR 1 of its "Delivery" section. The account security page is PR 2 and gets its own plan.

## Global Constraints

- Permissions that make MFA required: `user.invite`, `user.deactivate`, `role.manage`, `org.settings`, `integration.manage`, `backup.run`, `data_retention.manage`, `candidate.export`, `report.export`. Code checks these keys, never role names.
- Challenge lifetime: 5 minutes for a code, 15 minutes for setup. 32 random bytes, stored only as a SHA-256 hash, cookie HttpOnly and limited to `/api/auth`.
- TOTP: 6 digits, 30 seconds, one step of tolerance each way. A time step is accepted once.
- Lock: 5 wrong guesses in a row lock for 5 minutes; every five more double it, up to 1 hour. Counted per user in the database.
- Recovery codes: 10, at least 80 random bits each, stored as hashes, single use. Case, spaces and dashes are ignored.
- `MFA_REQUIRED` defaults to true; false is refused unless there is at least one allowed origin and all are local.
- Codes, secrets, recovery codes and keys never reach logs, audit data or error details. Responses of the sign-in routes carry `Cache-Control: no-store`.
- Project rules in `CLAUDE.md` apply: org-scoped table rules, composite FKs, `DbSession`, taxonomy errors, parameterized SQL, audit in the same transaction, 4-space indent, short comment on every function, loop and conditional.
- Commits: Conventional Commits, subject up to 72 characters, body lines up to 72, only a `Co-Authored-By` trailer, no session link. Every commit is gated on its passing checks.
- Never start or stop a database. One test suite at a time (shared `openflow_test`).

Commands, from `server/`: `nix develop .. -c uv run pytest <paths> -q`, `uv run ruff format .`, `uv run ruff check .`, `uv run pyright`. From `web/`: `nix develop .. -c npm test`, `npm run lint`, `npm run typecheck`.

## Review Focus

1. **Plain HTTP on an office network:** the browser has no `navigator.clipboard` there. The recovery codes page must not crash or show a Copy button that does nothing. (Task 6)
2. **Codes typed as apps show them:** `123 456`, full-width digits, or a recovery code in lower case with spaces are accepted. (Task 4)
3. **The encryption key was changed or lost:** sign-in answers with an internal error that names no secret, nobody gets in, and `reset-mfa` still works. (Tasks 4 and 5)
4. **Double click or Enter twice on the code:** one session, and the page ends signed in, not on an error. (Tasks 3 and 6)
5. **A second tab signs in as the same user:** the first tab's challenge is replaced, and its code gets "sign-in timed out" and returns to the password step. (Tasks 3 and 6)

---

### Task 1: Settings, secrets and a local test origin

**Files:**
- Modify: `server/pyproject.toml`, `server/uv.lock` (`uv add pyotp cryptography segno`)
- Modify: `server/openflow/core/config.py`, `server/openflow/cli.py`
- Create: `server/openflow/core/mfa_secrets.py`
- Modify: `server/tests/conftest.py` and every test that uses `http://testserver`, `nix/packaging.nix` (pytest check), `nix/dev-env.nix`, `deploy/compose.yaml`, `deploy/.env.example`
- Test: `server/tests/test_config.py`, `server/tests/test_mfa_secrets.py`, `server/tests/test_orgs.py` (CLI tests live there)

**Interfaces:**
- Produces, in `Settings`: `mfa_required: bool = True`; `mfa_encryption_keys: SecretStr` (required).
- Produces, in `core/mfa_secrets.py`:
  - `new_encryption_key() -> str`
  - `class SecretCipher: __init__(self, keys: str)`, `encrypt(self, user_id: UUID, secret: str) -> bytes`, `decrypt(self, user_id: UUID, token: bytes) -> str`. Raises `ValueError` for invalid keys, and `AppError(error_catalog.AUTH_MFA_SECRET_UNREADABLE)` when a value does not decrypt or belongs to another user.
  - `new_totp_secret() -> str`; `matched_time_step(secret: str, code: str) -> int | None` (one step of tolerance); `qr_data_uri(secret: str, email: str) -> str` (issuer `OpenFlow`)
  - `new_recovery_codes() -> list[str]` (10, shaped `XXXX-XXXX-XXXX-XXXX`, base32 of 10 random bytes); `normalize_code(text: str) -> str` (NFKC, upper case, no whitespace or dashes); `hash_recovery_code(code: str) -> bytes` (normalizes, then SHA-256)
- Produces, in `tests/conftest.py`: `TEST_ORIGIN = "http://localhost"`, used by every client and by `test_settings`; `test_settings` has `mfa_required=False` and a generated key.
- Error spec: `auth.mfa_secret_unreadable`, kind `internal`, 500, "The authenticator secret could not be read".

- [ ] **Step 1: Write the failing tests**

`test_config.py`, extending its environment helpers with a valid key:

```python
def test_mfa_is_required_by_default(...): assert settings.mfa_required is True
@pytest.mark.parametrize("value", [None, "", "not-a-key", "valid-key,not-a-key"])  # valid-key: a generated one
def test_settings_reject_missing_or_invalid_mfa_keys(...): ValidationError naming mfa_encryption_keys, never containing the value
@pytest.mark.parametrize("origins", ["https://hr.example.com", "http://localhost:8080,https://hr.example.com", ""])
def test_mfa_can_only_be_optional_on_local_origins(...): MFA_REQUIRED=false raises ValidationError
def test_mfa_optional_on_local_origins_starts(...): MFA_REQUIRED=false and http://localhost:8080 gives mfa_required False
```

`test_mfa_secrets.py`:

```python
def test_secret_round_trip(): decrypt(user, encrypt(user, "ABC")) == "ABC"; b"ABC" not in the token
def test_secret_of_another_user_is_refused(): AppError code "auth.mfa_secret_unreadable"
def test_unknown_key_is_refused(): a cipher with another key raises the same code; str(error) holds no token and no key
def test_old_key_still_decrypts_after_rotation(): SecretCipher(f"{new},{old}") decrypts a value from SecretCipher(old)
def test_matched_time_step_accepts_neighbours_only(): offsets -1, 0, 1 return the step of that code; -2, 2, "" and "abcdef" return None
def test_recovery_codes(): 10 distinct codes matching ^[A-Z2-7]{4}(-[A-Z2-7]{4}){3}$
def test_code_normalization(): normalize_code(" abcd-efgh ") == "ABCDEFGH"; normalize_code("１２３ ４５６") == "123456"
def test_qr_holds_no_plain_secret_in_errors_and_is_svg(): qr_data_uri(...) starts with "data:image/svg+xml"
```

`test_orgs.py`: `test_new_mfa_key_prints_a_usable_key_without_settings` runs `new-mfa-key` with `MIGRATION_DATABASE_URL` unset: exit 0, and `SecretCipher(output.strip())` works.

Freeze time by passing a fixed clock: `matched_time_step` takes an optional keyword `at: datetime | None = None`.

- [ ] **Step 2: Run them.** Expected: FAIL (missing module and settings).
- [ ] **Step 3: Implement.** Share the local-origin check: `check_local_only_switches` replaces `check_demo_tour` and applies the origin rule to `DEMO_TOUR=true` and to `MFA_REQUIRED=false`, naming the setting in the message. The password rule stays for the tour only. Use PyOTP's `verify_and_get_timecode(code, for_time=..., valid_window=1)` and catch `pyotp.OTPVerificationError`; confirm both against the locked version. Accept only six ASCII digits after `normalize_code`. Encrypt the text `f"{user_id}:{secret}"` and compare the id after decrypting.
- [ ] **Step 4: Settings outside the code**
  - `nix/dev-env.nix`: `env` gains `MFA_ENCRYPTION_KEYS` with a fixed generated key and the comment "public development key, never use it elsewhere"; `appEnv` gains `MFA_REQUIRED = "\${MFA_REQUIRED:-false}"`, so a value that is already set wins and the requirement can be tried in dev.
  - `nix/packaging.nix` pytest check: `ALLOWED_ORIGINS="http://localhost"` and the same development key.
  - `deploy/compose.yaml`, server only: `MFA_REQUIRED: "true"` as a literal with the comment that the example origin is local too; `MFA_ENCRYPTION_KEYS: ${MFA_ENCRYPTION_KEYS:?set MFA_ENCRYPTION_KEYS in .env}`.
  - `deploy/.env.example`: the variable with the value `change-me-mfa-key` (compose runs nothing while it is unset, and the server refuses this value), the command that makes a key (`docker compose run --rm --no-deps --entrypoint openflow server new-mfa-key`), and the warning that losing it means resetting everyone's MFA, so back it up apart from the database.
- [ ] **Step 5: Run the full server suite, ruff and pyright.** Expected: all pass; `grep -rn testserver server/tests nix` finds nothing.
- [ ] **Step 6: Commit** `feat(auth): add mfa settings and secret handling`

---

### Task 2: Tables and the check on every request

**Files:**
- Create: `server/alembic/versions/0007_mfa.py`, `server/openflow/models/mfa.py`, `server/openflow/core/mfa_policy.py`
- Modify: `server/openflow/models/__init__.py`, `server/openflow/models/session.py`, `server/openflow/repositories/sessions.py`, `server/openflow/core/authz.py`, `server/openflow/services/auth.py`
- Test: `server/tests/test_rls.py`, `server/tests/conftest.py` (`seed_one_org`), `server/tests/test_mfa_policy.py`, `server/tests/test_authz.py`

**Interfaces:**
- Consumes: `Settings.mfa_required`.
- Produces:
  - `core/mfa_policy.py`: `MFA_REQUIRED_PERMISSIONS: frozenset[str]`; `grants_require_mfa(grants: Mapping[str, Scope]) -> bool`
  - `repositories/sessions.py`: `@dataclass(frozen=True) ResolvedSession(user_id: UUID, org_id: UUID, mfa_verified_at: datetime | None)`, returned by `resolve_session`; `insert_session(..., mfa_verified: bool)`
  - Tables:
    - `login_challenges`: `id`, `org_id`, `user_id`, `token_hash bytea UNIQUE`, `purpose text CHECK (purpose IN ('code','setup'))`, `pending_secret bytea`, `created_at`, `expires_at`, `UNIQUE (org_id, user_id)`, and a CHECK that `pending_secret` is set exactly when the purpose is `setup`
    - `mfa_credentials`: `id`, `org_id`, `user_id`, `secret bytea`, `last_time_step bigint NOT NULL`, `failed_attempts int NOT NULL DEFAULT 0`, `locked_until timestamptz`, `created_at`, `UNIQUE (org_id, user_id)`
    - `mfa_recovery_codes`: `id`, `org_id`, `user_id`, `code_hash bytea`, `used_at`, `created_at`, `UNIQUE (org_id, user_id, code_hash)`
    - `sessions.mfa_verified_at timestamptz NULL`
  - App role grants: `login_challenges` all four; the other two `SELECT, INSERT, UPDATE` (PR 2 adds DELETE when a feature needs it).
  - Function `auth_resolve_login_challenge(p_token_hash bytea) RETURNS TABLE (user_id uuid, org_id uuid, purpose text, pending_secret bytea)`: unexpired, active user. `auth_resolve_session` is dropped and recreated with a third column `mfa_verified_at`.

- [ ] **Step 1: Write the failing tests**
  - `test_rls.py`: the three tables in `ORG_SCOPED_TABLES`, `INSERT_FOR_OTHER_ORG` and the cross-org FK map; the two append-mostly ones in `NO_DELETE_TABLES`; the new function in the "not executable by public" test (now 3 rows); no result for an expired challenge and for an inactive user.
  - `test_mfa_policy.py`:

```python
def test_presets_that_must_use_mfa():
    required = {key for key, preset in PRESET_ROLES.items() if grants_require_mfa(preset.grants)}
    assert required == {"owner", "hr_admin", "recruiter"}
def test_listed_permissions_exist(): MFA_REQUIRED_PERMISSIONS <= set(REGISTRY)
def test_any_scope_counts(): grants_require_mfa({"candidate.export": "own"}) is True
```

  - `test_authz.py`, with an app whose settings have `mfa_required=True` and sessions inserted directly:

```python
async def test_password_only_session_of_a_privileged_user_is_refused(): owner without mfa_verified_at -> 401 auth.not_authenticated
async def test_verified_session_is_accepted(): same user, mfa_verified_at set -> 200
async def test_optional_user_needs_no_second_factor(): evaluator -> 200
async def test_gaining_a_listed_permission_ends_password_only_access():
    # evaluator: 200; another connection grants role "recruiter"; the very next request -> 401
async def test_requirement_can_be_off(): mfa_required=False, owner without it -> 200
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** The migration follows `0006_notifications.py` (frozen helpers) and the ownership steps of `0001_foundation.py` lines 183-194. `downgrade` restores the two-column function. `get_principal` checks right after `load_principal` and before `touch_last_seen`, and raises the ordinary `not_authenticated()`. Existing callers pass `mfa_verified=False`.
- [ ] **Step 4: Run the full server suite, ruff and pyright.** Expected: all pass.
- [ ] **Step 5: Commit** `feat(auth): refuse password-only sessions of privileged users`

---

### Task 3: Sign-in with setup and code

**Files:**
- Create: `server/openflow/services/mfa.py`, `server/openflow/repositories/mfa.py`, `server/openflow/repositories/login_challenges.py`, `server/openflow/api/routers/mfa.py`
- Modify: `server/openflow/services/auth.py`, `server/openflow/api/routers/auth.py`, `server/openflow/schemas/auth.py`, `server/openflow/core/security.py`, `server/openflow/core/csrf.py`, `server/openflow/core/error_catalog.py`, `server/openflow/main.py`
- Test: `server/tests/test_mfa_sign_in.py`, `server/tests/test_csrf.py`, `server/tests/test_auth.py`, and the sign-in helpers of other tests if they read the body

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces, HTTP:
  - `POST /api/auth/login` → 200 with one of
    `{"status": "signed_in", "me": Me}`,
    `{"status": "mfa_code"}`,
    `{"status": "mfa_setup", "secret": str, "qr_data_uri": str}`
  - `POST /api/auth/mfa/setup` `{"code": str}` → `{"me": Me, "recovery_codes": [10 strings]}`
  - `POST /api/auth/mfa/verify` `{"code": str}` → `Me`
  - Errors: `auth.mfa_invalid_code` (401, "That code did not work"); `auth.login_challenge_invalid` (401, "Your sign-in timed out, enter your password again"); both kind `permission`.
- Produces, Python:
  - `core/security.py`: `LOGIN_CHALLENGE_COOKIE = "openflow_login"`
  - `services/auth.py`: `async open_session(session, principal: Principal, *, ttl_hours: int, second_factor: Literal["none", "totp", "recovery_code"]) -> LoginResult`; audits `auth.login` with `{"second_factor": ...}` and stores `mfa_verified_at` unless it is `none`
  - `services/mfa.py`: `async verify_code(session, token: str | None, code: str, *, cipher: SecretCipher, ttl_hours: int) -> LoginResult | AppError`. It **returns** the error for a wrong code, and raises only when nothing has to be kept. Task 4 relies on this.

Rules the tests pin:
- An account with a credential always gets `mfa_code`, whatever the setting. Without one, `mfa_setup` when the setting is on and the grants require it, otherwise `signed_in`.
- A challenge never sets the session cookie; a session clears the challenge cookie.
- A new challenge replaces the user's old one (`INSERT ... ON CONFLICT (org_id, user_id) DO UPDATE`). Success consumes it with `DELETE ... RETURNING`; no row means `auth.login_challenge_invalid`.
- A challenge only fits its own route: `setup` on `/verify`, or `code` on `/setup`, is `auth.login_challenge_invalid`.
- The credential row is locked with `FOR UPDATE` before the code is compared. After the lock the challenge is read again: if it is gone (a double click whose first request won), the answer is `auth.login_challenge_invalid` and nothing is counted as a wrong guess. A time step not greater than `last_time_step` is a wrong code. Confirming setup stores its own time step, so that code cannot be used again. If a credential already exists at confirmation, the challenge is invalid.

- [ ] **Step 1: Write the failing tests** in `test_mfa_sign_in.py`, with `mfa_client` (settings copied with `mfa_required=True`) and helpers `code_for(secret, steps=0)` (PyOTP, current time plus `steps * 30` seconds) and `enrolled(client, user) -> str` (signs in, confirms setup, logs out, returns the secret). Never sleep.

```python
async def test_password_alone_opens_nothing():
    # owner, login -> "mfa_setup"; no session cookie; /api/auth/me, /api/jobs, /api/roles -> 401
async def test_setup_signs_in_and_returns_ten_codes(): me works; 10 codes; audit has auth.mfa_enabled and auth.login with second_factor "totp"
async def test_enrolled_user_needs_a_code(): login -> {"status": "mfa_code"} only; code_for(secret, 1) -> 200; /me works
async def test_wrong_setup_code_keeps_the_challenge(): 401 auth.mfa_invalid_code, then the right code works
async def test_wrong_code_keeps_the_challenge(): same for /verify
async def test_code_works_once(): the setup code and then an accepted code are both refused at the next sign-in
async def test_two_simultaneous_requests_open_one_session(): asyncio.gather of two -> statuses sorted [200, 401]; the 401 is auth.login_challenge_invalid; one sessions row; failed_attempts 0
async def test_expired_used_missing_and_replaced_challenges(): all 401 auth.login_challenge_invalid
async def test_challenge_of_another_user_uses_that_users_secret(): A's code with B's challenge -> 401 auth.mfa_invalid_code
async def test_challenge_fits_only_its_purpose(): both directions
async def test_deactivated_user_cannot_finish(): is_active=false after the password -> 401 auth.login_challenge_invalid
async def test_optional_user_signs_in_directly(): evaluator -> "signed_in" with me
async def test_challenge_lifetimes(): expires_at - created_at is 5 and 15 minutes; cookie max-age 300 and 900, path /api/auth, httponly
async def test_nothing_secret_is_stored_or_logged(capsys): token, secret and codes absent from the tables as plain text, from audit_log.data and from the log output
async def test_responses_are_not_cached(): Cache-Control: no-store on all three routes, also when they answer with an error returned through respond()
```

`test_csrf.py`: a POST that carries only the challenge cookie with a foreign or missing Origin → `request.bad_origin`.

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Routers stay thin. For a returned error the route answers with `respond(request.scope, error)`, so the transaction commits; say so in a comment. All three routes use `public_route()`. The router builds the `SecretCipher` from the settings once per app (`app.state`).
- [ ] **Step 4: Adapt existing tests.** `body == response.json()` in `test_auth.py` compares with `response.json()["me"]`. Change no other expectation.
- [ ] **Step 5: Run the full server suite, ruff and pyright.** Expected: all pass, the whole-tour test included.
- [ ] **Step 6: Commit** `feat(auth): ask for an authenticator code at sign-in`

---

### Task 4: Recovery codes and the lock

**Files:**
- Modify: `server/openflow/services/mfa.py`, `server/openflow/repositories/mfa.py`, `server/openflow/core/error_catalog.py`
- Test: `server/tests/test_mfa_sign_in.py`

**Interfaces:**
- Consumes: `verify_code` from Task 3.
- Produces: `/api/auth/mfa/verify` also accepts recovery codes. Error `auth.mfa_locked` (429, kind `rate_limited`, "Too many wrong codes, try again later") with `Retry-After` in seconds. Audit actions `auth.mfa_failed`, `auth.mfa_locked`, `auth.recovery_code_used` (data: codes left).

- [ ] **Step 1: Write the failing tests**

```python
async def test_recovery_code_signs_in_once(): 200, then the same code at the next sign-in -> 401; audit says 9 left
@pytest.mark.parametrize("typed", [lower case, with spaces for dashes, without dashes])
async def test_recovery_code_spelling(typed)
async def test_totp_spelling(): "123 456" style and full-width digits of a valid code -> 200
async def test_five_wrong_codes_lock(): five 401, then 429 auth.mfa_locked even for a right code; 1 <= Retry-After <= 300
async def test_wrong_recovery_codes_count_too(): 3 wrong TOTP and 2 wrong recovery codes lock
async def test_lock_survives_new_challenge_and_restart(): sign in again, and through a second create_app -> still 429
async def test_lock_grows(): failed_attempts set to 9, 14, 19, 24 and 29 -> one wrong code locks for 10, 20, 40, 60 and 60 minutes
async def test_after_the_lock_a_right_code_works_and_resets(): locked_until moved to the past -> 200, failed_attempts 0, locked_until NULL
async def test_attempts_while_locked_do_not_count(): failed_attempts stays 5
async def test_concurrent_wrong_codes_all_count(): gather of 10 -> five 401 and five 429
async def test_failures_are_audited(): five auth.mfa_failed and one auth.mfa_locked, none with the typed code
async def test_changed_encryption_key(): an app with another key -> 500 auth.mfa_secret_unreadable, no session, no secret in body or log
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Six digits after `normalize_code` are a TOTP code; anything else is a recovery code. A recovery code is used with `UPDATE ... SET used_at = now() WHERE code_hash = :hash AND used_at IS NULL`. Lock minutes after `n` failures, when `n` is a multiple of 5: `min(5 * 2 ** (n // 5 - 1), 60)`. Use the database clock for the lock.
- [ ] **Step 4: Run the full server suite, ruff and pyright.** Expected: all pass.
- [ ] **Step 5: Commit** `feat(auth): add recovery codes and lock wrong codes`

---

### Task 5: The reset command

**Files:**
- Modify: `server/openflow/cli.py`, `server/openflow/services/mfa.py`, `server/openflow/repositories/mfa.py`, `server/openflow/core/error_catalog.py`
- Test: `server/tests/test_mfa_reset.py`

**Interfaces:**
- Produces: `openflow reset-mfa --email <address>`; `services/mfa.py`: `async reset(session, email: str) -> None`; error `auth.user_not_found` (404, kind `not_found`, "No user has this email address"), used by the command only.

- [ ] **Step 1: Write the failing tests** (CLI through `asyncio.to_thread(runner.invoke, ...)`, with `cli_database_env`)

```python
async def test_reset_removes_mfa_and_sessions(): exit 0; credential, recovery codes, challenges and sessions of that user are gone; the old session -> 401; the next sign-in -> "mfa_setup"
async def test_reset_touches_nobody_else(): another enrolled user in the same org and one in org B keep credential and session
async def test_reset_is_audited(): auth.mfa_reset, actor_id NULL, data {"via": "cli"}
async def test_reset_unknown_email(): exit 3, "Error [auth.user_not_found]: ..."
async def test_reset_user_without_mfa(): exit 0
async def test_reset_works_without_the_key(): MFA_ENCRYPTION_KEYS unset, or different from the one used -> exit 0
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** like `create_org_in_database`. The owner role may call `auth_find_user` because `db/bootstrap.sql` makes it a member of `openflow_auth`; the first test proves it. The command prints what it did and that the person sets MFA up again at the next sign-in.
- [ ] **Step 4: Run the full server suite, ruff and pyright.** Expected: all pass.
- [ ] **Step 5: Commit** `feat(cli): add reset-mfa`

---

### Task 6: The login page steps

**Files:**
- Create in `web/src/features/auth/`: `MfaCodeStep.tsx`, `MfaSetupStep.tsx`, `RecoveryCodesStep.tsx`, `signInErrors.ts`, and tests beside them
- Modify: `web/src/features/auth/authApi.ts`, `LoginPage.tsx`, `LoginPage.test.tsx`, `useSwitchUser.ts`, `useSwitchUser.test.tsx`, `web/src/lib/errorCodes.ts`, `web/src/features/tour/tourTestKit.tsx`, `web/src/features/tour/switchFailure.ts`, `TourPanel.test.tsx`, `TourCard.test.tsx`

**Interfaces:**
- Consumes: the HTTP shapes of Task 3 and the codes of Tasks 3 and 4.
- Produces, `authApi.ts`:

```ts
export type SignInResult =
    | { status: "signed_in"; me: Me }
    | { status: "mfa_code" }
    | { status: "mfa_setup"; secret: string; qr_data_uri: string };
export async function login(email: string, password: string): Promise<SignInResult>;
export async function verifyMfaCode(code: string): Promise<Me>;
export async function confirmMfaSetup(code: string): Promise<{ me: Me; recovery_codes: string[] }>;
```

- Produces, `useSwitchUser.ts`: `class SecondFactorNeededError extends Error`, thrown (wrapped in `SessionLostError`) when `login` does not answer `signed_in`.

Copy fixed by the spec:
- Headings: "Enter your code", "Set up your authenticator app", "Save your recovery codes".
- Wrong code: "That code did not work. Check that your phone's clock is right, and try the newest code."
- Invalid challenge: back to the password step with "Your sign-in timed out. Enter your password again."
- Locked: "Too many wrong codes. Try again later.", with the minutes when the server sends `Retry-After`. The API client gives `ApiError` an optional `retryAfterSeconds` for this.
- Recovery step: "Each works once, if you lose your phone. They are not shown again.", checkbox "I saved these codes".
- Tour: "This account asks for a code from an authenticator app, so the tour cannot sign in to it. Resetting the sample data removes that.", with the reset hint shown.

- [ ] **Step 1: Write the failing tests**
  - Password → `signed_in`: goes to `?next=` as before. `mfa_code`: the code step is shown, the password form and the sample accounts are gone, the code field has focus, `autocomplete="one-time-code"` and `inputmode="numeric"`. A right code goes to `?next=`.
  - "Use a recovery code" switches the field to text input with its own label, and back. "Back to sign in" returns to the empty password form.
  - `mfa_setup`: image with alt text "QR code for your authenticator app", the secret as text in groups of four, then the recovery codes. Continue is disabled until the box is checked, then goes to `?next=`.
  - Wrong code, locked and timed-out messages as above; a wrong code keeps the step, clears the field and focuses it.
  - Submitting twice quickly sends one request.
  - `navigator.clipboard` undefined: no Copy button, no crash, Download still there. The downloaded text holds all ten codes.
  - Neither the secret nor a code is written to `localStorage`, `sessionStorage` or the query cache.
  - `useSwitchUser`: `mfa_code` and `mfa_setup` reject with `SessionLostError` whose cause is `SecondFactorNeededError`. The tour panel then ends on the login card with the tour message, progress kept.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** The step lives in component state of `LoginPage`. `startSession` runs when the visitor leaves for the app, after Continue in the setup case. Errors go through `signInErrors.ts`, which takes over `describeLoginError`. Existing login mocks change from `Me` to `{ status: "signed_in", me }`.
- [ ] **Step 4: Run the web tests twice, lint and typecheck.** Expected: all pass.
- [ ] **Step 5: Commit** `feat(web): add the authenticator steps to sign-in`

---

### Task 7: Docs

**Files:**
- Create: `docs/decisions/0015-multi-factor-sign-in.md`
- Modify: `README.md`, `CLAUDE.md`, `AI_DISCLOSURE.md`, `docs/decisions/0014-guided-demo-tour.md` (its note that the sample accounts have no answer for MFA yet)

- [ ] **Step 1: ADR 0015**: context, decision, alternatives B and C, consequences and the spec's known limits; ends with `## AI Assistance` and its two boxes, the second unticked.
- [ ] **Step 2: README**: who must use MFA, what happens at the first sign-in, lost phone (recovery code, then `reset-mfa`), the encryption key and its backup, that demo and dev do not require it, and that an existing `deploy/.env` must gain `MFA_ENCRYPTION_KEYS`.
- [ ] **Step 3: CLAUDE.md**, backend rules: new sensitive permissions go into `MFA_REQUIRED_PERMISSIONS`; a route that must keep what it wrote although it answers with an error returns `respond(...)` instead of raising.
- [ ] **Step 4: AI_DISCLOSURE.md**: one row for this session (date, link, work).
- [ ] **Step 5: Check** every command, setting and path named in the docs against the code.
- [ ] **Step 6: Commit** `docs: explain multi-factor sign-in`

---

## Final verification

- [ ] `nix flake check --keep-going --print-build-logs --max-jobs 1` → "all checks passed!". It also proves that the new Python packages build with Nix.
- [ ] `git grep -n "MFA_REQUIRED" -- deploy` shows only the literal `"true"`.
- [ ] `spec-reviewer` on the whole branch against the spec and this plan.

**The owner checks in the browser**, with an authenticator app on a phone. Demo and dev do not require MFA, so step 1 starts dev with the requirement on.

1. `env MFA_REQUIRED=true nix run .#dev`
2. Open http://localhost:5173 and sign in as `recruiter@demo-a.test`: the setup page appears. Scan, type the code, save the recovery codes.
3. Log out and sign in with a code, then once with a recovery code.
4. Sign in as `evaluator@demo-a.test`: no code is asked.
5. Narrow the window on each step.
6. Stop it with Ctrl-C. `nix run .#demo`: the tour still works as before.

To undo step 2 afterwards, with dev running, from `server/`: `nix develop .. -c uv run openflow reset-mfa --email recruiter@demo-a.test`
