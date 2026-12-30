# 0018. MFA is decided per user, and follows the roles by default

Date: 2026-12-30
Status: Accepted

## Context

ADR 0015 made MFA depend on permissions alone. An organization could not
excuse one person or ask it of someone with a plain role, and a new
installation's owner had no say. A lost phone without recovery codes needed
someone with access to the server.
Design: `docs/superpowers/specs/2026-12-15-user-management-design.md`.

## Decision

- **Three settings, stored in `users.mfa_policy`.** `roles` (the default)
  requires MFA while the user holds a permission in
  `MFA_REQUIRED_PERMISSIONS`. `required` and `not_required` hold whatever the
  roles are. Existing users start on `roles`, so nothing changes for them.
- **Read on every request**, like the permissions. A user who now needs MFA
  and signed in without it is refused at the next request, signs in again and
  sets it up.
- **An existing authenticator is always asked for.** `not_required` does not
  remove it; the user turns it off on their account page.
- **`role.manage` decides it**, under the rules of ADR 0017: the admin's own
  password, and only for users who have nothing the admin lacks. Someone who
  may only create users leaves it to the roles.
- **Nobody changes their own setting or resets their own MFA.**
- **A stale form cannot undo the setting.** An edit sends
  `expected_mfa_policy` next to `expected_role_keys`. If it differs by now,
  the answer is `user.changed` (409).
- **"Reset MFA" on the edit page** removes the authenticator and recovery
  codes and ends the user's sessions and any sign-in in progress. Without an
  authenticator the button is not shown and the route changes nothing. `openflow reset-mfa` stays for the owner
  who has nobody to ask, and both use `remove_mfa`.
- **Lock order of a reset:** lock the user, delete the sessions, lock the credential, delete
  the challenge, recovery codes and credential, delete the sessions again. A
  request on the account page holds its session and then waits for the
  credential, so locking the credential first deadlocked. A code check holds
  the credential and then opens a session, which the second delete removes.
- **The first owner is asked once.** `create-org` sets
  `users.mfa_choice_pending`. After the right password the owner gets a login
  challenge with the purpose `mfa_choice`, for 15 minutes, and no session. The
  page suggests no answer. The answer sets `required` or `not_required`, and
  the sign-in goes on with the setup or a session. Until an answer is stored,
  every sign-in asks again. A change of the setting by another admin also
  answers it. An owner who already has an authenticator is asked for its code
  instead, and resetting that authenticator closes the question, so that
  nobody can decline MFA with the password alone.
- **`MFA_REQUIRED=false` turns every requirement off**, including `required`,
  and the question waits. The forms say that the setting has no effect.
- **Audited:** the setting before and after in `user.created` and
  `user.updated`, the answer as `user.mfa_policy_chosen`, and a reset as
  `auth.mfa_reset` with `via: admin`.

## Rejected alternatives

- **A plain yes or no per user.** It goes stale when the roles change: a user
  who later gets a powerful role would not be covered.
- **One switch per organization.** The owner preferred to decide per person.
- **Letting an admin set up MFA for someone else.** The code belongs on that
  person's phone.
- **Letting people change their own setting.** A stolen session and password
  could then lift the requirement.
- **Asking the first owner after the sign-in.** The session would exist
  already, and closing the page would skip the question.

## Consequences

- **`not_required` on a privileged user leaves only the password.** Where an
  admin chooses it, a stolen password is enough. The audit log shows who did.
- **After a reset, the first setup trusts the password**, as in ADR 0015:
  whoever knows it can set up their own phone. An admin with `role.manage` can
  reset MFA and give a new password, and so sign in as someone with equal or
  fewer privileges. The audit log shows both steps.
- **A single owner cannot change their answer.** It takes a second admin with
  the same privileges. An owner who answered "not required" can still turn MFA
  on themselves.
- Whoever has the first owner's password first answers for them.
- A reset can still deadlock with a user who has a second session and changes
  their MFA at the same moment. Postgres ends one request, which answers with
  the retryable 503 `dependency.database_conflict`.
- Going back to migration `0010` forgets every setting. Users with plain roles
  set to `required` are no longer asked to set MFA up, and privileged users
  set to `not_required` need it again.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
