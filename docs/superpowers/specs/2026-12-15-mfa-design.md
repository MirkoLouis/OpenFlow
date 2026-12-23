# Multi-factor sign-in: design

Date: 2026-12-15
Status: approved by the owner on 2026-12-15, including "Organization's
choice", which was added after PR 1 merged

First of three pieces of the security phase. Separation of duties and
just-in-time access follow, each with its own design.

## Intent

Today a password is all it takes to open any OpenFlow account, and a hiring
system holds contact details, IDs and salary expectations. After this
change, a stolen password alone does not open a privileged account. The
next two pieces rely on it, because both ask who really did something.

**For:** organizations that run OpenFlow themselves, including government
buyers such as DepEd (my reading; the owner was shown it and did not
object).

## Decided by the owner

- Authenticator app codes (TOTP) only. Passkeys wait for the packaging
  phase, where HTTPS gets set up.
- There is no session until the code is right (approach A).
- The rules in "Who must use it", "Lost phone" and "Changing it" below were
  shown before the approach was picked, and none was changed.

## Goals

1. An account that must use MFA cannot be used with a password alone.
2. It works on every installation, including plain HTTP on an office network.
3. Someone who loses their phone gets back in without weakening the rule
   for everyone else.
4. Demo, dev and the guided tour stay as easy to use as they are now.

**Non-goals:** passkeys, SMS or email codes, "remember this device", a user
management page, email alerts about MFA changes.

**Anti-goals:**
- A route that accepts a half-finished sign-in.
- The only owner locked out with no way back.
- A production install that runs without the requirement by accident.

## Approaches

| | Approach | Trade-off |
|---|---|---|
| **A, chosen** | A correct password gives a short-lived login challenge; the session exists only after the code | A mistake leaves someone signed out. One more table |
| B | A normal session marked "MFA pending" | Least code, but one forgotten check lets a password-only user in |
| C | An identity provider such as Keycloak | Brings passkeys, but every buyer runs and updates another server |

## Who must use it

The requirement follows permissions and never role names, so it also holds
for roles that buyers create later. Holding any of these makes it required:

`user.view`, `user.invite`, `user.deactivate`, `role.manage`, `org.settings`,
`integration.manage`, `backup.run`, `data_retention.manage`,
`candidate.export`, `report.export`

With the preset roles that means Owner, HR Admin and Recruiter. Hiring
manager, Evaluator and Viewer may turn it on themselves. One constant holds
the list, and a test pins the result for all six presets. The check takes
the user's current grants, at any scope, so that temporary grants count
later without a change here. New permissions are added to the list when
they are as sensitive as these.

**It is also checked on every request.** A session records whether a second
factor was used. A session without one is refused as "not signed in" as
soon as its user must use MFA. So a user who gains such a permission has to
sign in again, and so does everyone with the requirement after the upgrade.
Other sessions survive the upgrade.

## What people see

```
Email + password ─┬─ has MFA ───────────► code page ──────────► signed in
                  ├─ required, not set up ► setup page ► codes ► signed in
                  └─ optional, not set up ──────────────────────► signed in

 Enter your code                      Set up your authenticator app
 ┌───────────────────────────┐        ┌───────────────────────────────┐
 │ 6-digit code  [ 123456 ]  │        │ 1 Scan this with your app     │
 │ [ Sign in ]               │        │   [QR]  or type: JBSW Y3DP …  │
 │ Use a recovery code       │        │ 2 Type the code it shows [  ] │
 │ Back to sign in           │        │ [ Turn on ]                   │
 └───────────────────────────┘        └───────────────────────────────┘

 Save your recovery codes
 ┌───────────────────────────────────────────┐
 │ Each works once, if you lose your phone.  │
 │ They are not shown again.                 │
 │ ABCD-EFGH-JKLM-NPQR    … (10)             │
 │ [ Copy ] [ Download ]                     │
 │ [x] I saved these codes   [ Continue ]    │
 └───────────────────────────────────────────┘
```

- These are steps of the login page, and `?next=` still works afterwards.
- A wrong code says "That code did not work. Check that your phone's clock
  is right, and try the newest code." A locked account says when to try
  again. An expired challenge returns to the password with the reason.
- Reloading returns to the password step. Nothing about the sign-in is kept
  in browser storage.
- Someone who leaves before saving the recovery codes is already signed in
  and can create new ones on the account page.

**Account security page**, reached from the user's name in the header, for
everyone: whether MFA is on, how many recovery codes are left, and the
actions turn on, replace the authenticator, create new recovery codes and
turn off. The last is missing, with the reason, for users who must use MFA.

## Organization's choice

> Replaced by `2026-12-15-user-management-design.md`: the owner decides per
> user instead. Kept for the record.

OpenFlow is a template: its admins build their own hiring process, so they
also decide whether MFA is required. The owner asked for this after trying
PR 1. It replaces the fixed requirement for real installations.

```
 Should privileged users need a second factor?
 ┌──────────────────────────────────────────────────────────┐
 │ Owners, HR admins and recruiters can change access or    │
 │ export personal data.                                    │
 │ ( ) Require a code from an authenticator app             │
 │     A stolen password alone does not open these accounts │
 │ ( ) Do not require it                                    │
 │     Anyone can still turn it on for their own account    │
 │ [ Save ]        You can change this later.               │
 └──────────────────────────────────────────────────────────┘
```

- **A new organization has no answer yet.** Whoever holds `org.settings` (of
  the presets, only the Owner) is asked at the first sign-in, before anything
  else in the app. Neither answer is preselected. Until then nobody is
  required to use MFA.
- **Existing organizations stay on "required"** until someone changes it.
- The answer can be changed later on an organization security page with the
  same permission. The check on every request reads it, so a change applies
  from the next request.
- **Turning it off later** asks for the password, and for a code if the
  person has an authenticator. Authenticators stay as they are: whoever has
  one is still asked for a code until they turn it off themselves.
- **Choosing "require"** needs an authenticator on one's own account first,
  so that nobody signs themselves out by saving.
- Every change is audited, and everyone who holds a listed permission is
  notified.
- `MFA_REQUIRED=false` still turns the requirement off for a whole local
  installation. With true, the organization's answer counts.
- **Trade-off:** "privileged roles require MFA" becomes a choice with a
  recommendation. Where the answer is no, a stolen password is enough again.
- Choosing it per role is left to the role editor in phase 4.

## Rules

### Login challenge
- 32 random bytes in an HttpOnly cookie limited to `/api/auth`, stored only
  as a hash. **A wrong code leaves it usable; only success uses it up**, in
  one atomic step, so it can never open two sessions.
- It lasts 5 minutes for entering a code and **15 minutes for setup**,
  because installing an app takes longer.
- A new sign-in by the same user replaces the previous challenge.
- Its cookie triggers the same `Origin` check as the session cookie.
- Whether the user is still active is checked again at every step. A
  deactivated user's challenge is therefore worthless, without a hook in a
  deactivation feature that does not exist yet.
- Its routes are public routes for the coverage test, since nobody is signed
  in yet. Each one checks the challenge itself.

### Codes
- 6 digits, 30 seconds, and the step before and after the current one are
  accepted.
- Each code works once. The last accepted time step is stored and only a
  later one is accepted, in one atomic update, so that two simultaneous
  requests cannot both succeed.
- **Wrong guesses are counted in the database per user**, across challenges,
  restarts and server processes. Five in a row lock the second step for 5
  minutes; every five more double that, up to 1 hour. A success resets the
  count. Recovery codes use the same count.
- The count and its audit entry must be stored even though the request ends
  in an error, which normally undoes everything the request wrote.
- Wrong codes while confirming a new authenticator do not count: the secret
  is on that person's screen, so there is nothing to guess. On the account
  page ten of them end the setup, because a stolen session never saw the
  secret and could only guess. When replacing,
  the code from the old authenticator does count, and a lock blocks it.
- The existing login limiter is cleared by a correct password and therefore
  does not protect this step.

### Recovery codes
- Ten, random, at least 80 bits each, stored as hashes, shown once. Case,
  spaces and dashes do not matter when typing one.
- Using one signs the user in and uses it up. The account page then shows
  how many are left.
- Creating new ones invalidates all old ones.

### Lost phone
1. A recovery code works at sign-in and wherever a code is asked for.
2. Without codes, whoever runs the server uses
   `openflow reset-mfa --email <address>`. It removes the authenticator and
   recovery codes and ends all sessions and challenges of that user. The
   next sign-in starts setup again. Like the other commands it connects as
   the owner role and sets the organization first; emails are unique across
   organizations, and an unknown one is an error. It only deletes, so it
   does not need the encryption key. There is no reset page, because no user
   management page exists yet; phase 4 can add one.

### Changing it
- Turning on asks for the password. Replacing, creating new recovery codes
  and turning off ask for the password and a code.
- While replacing, the old authenticator works until the new one is
  confirmed. Replacing also creates new recovery codes.
- A session counts as second-factor verified after a code from the
  authenticator, after a recovery code, and after confirming a new
  authenticator. Turning MFA off removes that mark from the session.
- Wrong passwords here are limited like sign-in attempts.
- Every change ends the user's other sessions and gives the current one a
  new token.
- The server refuses to turn MFA off for a user who must use it.

### Secrets
- The authenticator secret is encrypted with a key from the required
  setting `MFA_ENCRYPTION_KEYS`. It holds one or more comma-separated keys:
  the first encrypts and all decrypt, so a key can be replaced.
- `openflow new-mfa-key` prints a key and needs no settings. The server
  refuses to start without a valid one. Only the server gets it, not the
  worker.
- The encrypted value is tied to its user, so a value copied to another
  user's row does not decrypt into a working secret.
- **Losing the key means resetting every user's MFA.** The deployment
  example says so and tells operators to back it up apart from the database.
- Codes, secrets and recovery codes never reach logs or the audit log, and
  responses that carry them are not cached.

### Audit
Recorded: turned on, replaced, turned off, recovery codes created, recovery
code used, wrong code, locked, reset from the command line (no actor, marked
as such). `auth.login` also records which second factor was used.

## Demo, dev and the tour

`MFA_REQUIRED` is true by default. Only the dev and demo launchers set it to
false. The server refuses to start with false unless every allowed origin is
local and there is at least one, sharing the check with `DEMO_TOUR`.
`deploy/compose.yaml` sets it to true literally, because its example address
is local too.

With false, nobody must use MFA on that installation: neither the sign-in
nor the check on each request requires it. Any account can still turn it on,
and is then always asked for a code. Switching back to true takes effect on
the next request of everyone who must use it.

The server tests use an address that does not count as local
(`http://testserver`). They move to a local one so that they can run with
false, and the start-up rule gets no exception for tests. Tests about MFA
run with true.

The launchers bring a fixed development key, which is public and must never
be used elsewhere.

If a visitor turns MFA on for a sample account, the tour cannot switch to it
by itself. It then ends on the login page and says that this account asks
for a code and that resetting the sample data removes it.

## Data

Three new tables, all with `org_id`, forced RLS, composite foreign keys and
entries in `tests/test_rls.py`:

| Table | Holds |
|---|---|
| `login_challenges` | Token hash, user, purpose, the not yet confirmed secret (encrypted), expiry |
| `mfa_credentials` | One per user: encrypted secret, last accepted time step, wrong guesses, locked until |
| `mfa_recovery_codes` | Code hash, user, when used |

`sessions` gains the time of the second factor (empty without one). For the
account page it also gains the not yet confirmed secret (encrypted), its
expiry and whether it replaces an authenticator: a change belongs to the
session that proved the password, and ends with it. `orgs` gains the answer
about the requirement, empty until someone gives it. A
challenge is found before the organization is known, so that lookup is a
SECURITY DEFINER function owned by `openflow_auth`, like the one for
sessions.

## How it meets the security principles

| Principle | How |
|---|---|
| Least privilege | A challenge allows only finishing the sign-in. The worker never gets the key |
| Need to know | Users see only their own MFA status |
| Separation of duties | Not affected; it is the next piece. A reset needs server access, not a role in the app |
| Zero trust | The second factor is checked on every request, not only at sign-in |
| RBAC | Permissions decide who must use it |
| Just-in-time access | The third piece. Temporarily gaining a listed permission triggers the requirement through the same check |
| MFA | This piece |

## Known limits

- **A fake login page can still trick someone into giving a code.** Only
  passkeys fix that.
- **First setup trusts the password.** Someone who steals it before the owner
  of the account has set up MFA, or after a reset, could set up their own
  phone. The audit log shows it.
- Someone who knows the password can keep the second step locked. The reset
  command does not prevent that; changing the password would, and there is
  no page for it yet.
- The server's clock has to be right within about 30 seconds.

## Delivery

Three PRs, each usable alone:

1. **Sign-in:** tables, setup and code steps at login, recovery codes, the
   requirement, the two commands, settings for deploy, dev and demo, tour
   message, ADR 0015.
2. **Account security page:** turn on, replace, new recovery codes, turn off.
3. **Organization's choice:** the question at the first sign-in, the setting,
   the notification. It comes after the page, because turning the requirement
   off leaves people with an authenticator that only the page can remove.

Between the two, optional users cannot turn MFA on yet, and a lost phone is
handled with a recovery code or the reset command.

## Checks that prove it

- A correct password alone gives no access to any protected route, for a
  user with MFA and for one who must set it up.
- A session without a second factor is refused on the next request after its
  user gains a listed permission, with no wait.
- A used code, a used recovery code, an expired or used challenge, and
  another user's challenge all fail.
- Two simultaneous requests with one code: one succeeds.
- The lock holds after a new challenge and after a restart.
- Turning MFA off is refused by the server for a user who must use it.
- The server does not start with a missing or invalid key, or with
  `MFA_REQUIRED=false` and an address that is not local.
- Every existing server test and the whole-tour test still pass.
- The owner checks the pages in the browser with a real authenticator app.

## Left to the builder

- Names and paths of routes, modules and constraints, and the exact wording
  apart from what is quoted here.
- Libraries, checked against their current documentation: PyOTP (its
  `verify_and_get_timecode` returns the time step that the single-use rule
  needs), `cryptography` (`MultiFernet` takes several keys) and Segno (QR
  codes as SVG, without dependencies).
- How the wrong-guess count outlives the failed request.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
