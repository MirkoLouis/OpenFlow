# 0015. Multi-factor sign-in: no session until the code is right

Date: 2026-12-15
Status: Accepted

## Context

A password was all it took to open any account, and a hiring system holds
contact details, IDs and salary expectations. A stolen password alone must
not open a privileged account. The rule has to work on every installation,
including plain HTTP on an office network, and must not lock out the only
owner. Design: `docs/superpowers/specs/2026-12-15-mfa-design.md`.

## Decision

- **Authenticator app codes (TOTP).** PyOTP, 6 digits, 30 seconds, one step
  of tolerance on each side. Passkeys need HTTPS and wait for the packaging
  phase.
- **A correct password gives a login challenge, not a session.** The
  challenge is a random token in an HttpOnly, SameSite=Strict cookie limited
  to `/api/auth`, stored as a hash. It allows only finishing the sign-in and
  lasts 5 minutes for a code and 15 for setup. Each user has one; a new
  sign-in replaces it.
- **Permissions decide who must use it, never role names.**
  `core/mfa_policy.py` holds the list. With the preset roles that is Owner,
  HR Admin and Recruiter. Since ADR 0018 this is the default, and an admin can
  decide otherwise per user.
- **The requirement is checked on every request.** `sessions.mfa_verified_at`
  records the second factor. `get_principal` refuses a session without one
  as soon as its user holds a listed permission. It looks like no session at
  all. A role change therefore applies on the next request.
- **Wrong codes are counted per user in the database.** Five in a row lock
  the second step for 5 minutes, and each further five double that, up to an
  hour. The count survives a new challenge, a restart and several server
  processes. Everything runs under the credential's row lock, and while
  locked no code is compared, so the answer reveals nothing.
- **A wrong code is returned, not raised.** `get_session` rolls back when a
  route raises, which would undo the count. The service returns the error,
  the route answers with `respond(...)` and the transaction commits.
- **Every code works once.** The last accepted time step is stored and only a
  later one is accepted. Ten recovery codes are stored as hashes and each is
  used up in one conditional update.
- **Secrets are encrypted with a key outside the database.**
  `MFA_ENCRYPTION_KEYS` (Fernet, through `MultiFernet`) goes to the server
  only, not to the worker. The encrypted value contains the user's id, so a
  value copied to another user's row does not work.
- **`MFA_REQUIRED` is true by default.** False is accepted only when every
  allowed origin is local. The dev and demo launchers set it to false;
  `deploy/compose.yaml` sets it to true literally.
- **Validation errors no longer repeat what was sent.** A 422 names the field
  (`loc`) and the kind of error (`type`). Before, a code or password that was
  too long came back in the answer. This applies to every route.
- **Login challenges are not audited.** They are short-lived state, like
  `sessions.last_seen_at`. What they lead to is audited: `auth.login` (with
  the second factor used), `auth.mfa_enabled`, `auth.mfa_replaced`,
  `auth.mfa_disabled`, `auth.recovery_codes_created`, `auth.mfa_failed`,
  `auth.mfa_locked`, `auth.recovery_code_used` and `auth.mfa_reset`.
- **A lost phone needs a recovery code or server access.**
  `openflow reset-mfa --username <name>` removes the authenticator, recovery
  codes, challenge and sessions of one user. It connects as the owner role
  and does not need the key. Since ADR 0018 an admin can do the same on the
  user's edit page.
- **Users manage their own MFA on the account page** (`/api/auth/mfa`).
  Turning it on asks for the password. Replacing the authenticator, creating
  new recovery codes and turning MFA off ask for the password and a code
  (step-up authentication), under the same limits and locks as the sign-in.
  Turning it off is refused while the user's permissions require it.
- **A started setup waits on the session that started it**, encrypted, for 15
  minutes. It ends with that session, and after ten wrong codes: they do not
  count towards the lock, but a stolen session must not be able to guess. It also records whether it replaces an
  authenticator, so a setup started with the password alone never replaces
  one that appeared since.
- **Every change signs out the user's other devices**, ends a sign-in that
  waits for its code and gives the current session a new token. The session
  still expires when it would have.
- **The app role may delete authenticators and recovery codes.** Turning MFA
  off and renewing codes need it. Row-level security keeps other
  organizations out; the queries filter on the user.

## Rejected alternatives

- **A normal session marked "MFA pending".** Least code, but one route that
  forgets the mark lets a password-only user in.
- **An identity provider such as Keycloak.** It brings passkeys, but every
  organization would have to run and update a second server.
- **Codes by SMS or email.** They need a provider, and an email account often
  falls with the same password.
- **Counting wrong codes in memory**, like the password limiter. A restart or
  a second process would reset the count.

- **Keeping a started setup in `login_challenges`.** Each user has one
  challenge, so a sign-in on another device would replace the setup.

## Consequences

- After the upgrade, everyone who must use MFA is signed out once and sets it
  up at the next sign-in. Other sessions continue.
- An existing `deploy/.env` must gain `MFA_ENCRYPTION_KEYS`; compose does not
  start without it.
- **Losing the key means resetting every user's MFA.** Recovery codes do not
  help then: the secret is decrypted before any code is compared. Back the
  key up apart from the database.
- Replacing the key means putting the new one first and keeping the old one
  in the list. Stored secrets are not encrypted again, so the old key is
  needed until every user who set up MFA with it has replaced their
  authenticator on the account page.
- A fake login page can still trick someone into giving a code. Only passkeys
  fix that.
- The first setup trusts the password: whoever has it before the account's
  owner sets up MFA, or after a reset, can set up their own phone. The audit
  log shows it.
- Someone who knows the password can keep the second step locked. There is no
  page to change a password yet.
- The server's clock has to be right within about 30 seconds.
- Closing the page while the setup is being confirmed can leave an account
  with an authenticator and recovery codes nobody saw. The account page
  creates new ones.
- The code that signed someone in does not work again on the account page;
  they wait for the next one, at most 30 seconds. Trying it counts as a wrong
  code.
- Two devices that change MFA at the same moment can block each other.
  Postgres then ends one request, which answers with a retryable error.
- The guided tour cannot switch to a sample account that has an
  authenticator. It says so and shows the reset command.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
