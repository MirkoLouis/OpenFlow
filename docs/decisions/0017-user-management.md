# 0017. Admins manage users and hand over a temporary password

Date: 2026-12-23
Status: Accepted

## Context

Users existed only through `openflow create-org` and the demo data. An owner
could not add a colleague, see who can do what, or turn an account off. The
app sends staff no email, so a new user needs another way in.
Design: `docs/superpowers/specs/2026-12-15-user-management-design.md`.

## Decision

- **A permission per action.** `user.view` shows the list and the choices of
  the form, `user.invite` creates, `role.manage` edits and gives a new
  temporary password, `user.deactivate` deactivates and reactivates. Owner and
  HR Admin have all four. Migration `0010` gives `user.view` to every role
  that had one of the other three.
- **Nobody hands out more than they have.** A role can be assigned only if the
  admin has every permission in it, at the same or a wider scope. The same
  comparison decides whom they may change.
- **Nobody acts on their own account.** Nobody changes their own roles, gives
  themselves a temporary password, or deactivates or reactivates themselves.
  With `role.manage` they may edit their own name, username and email address.
- **At least one active owner stays.**
- **Every change asks for the admin's own password**, under the sign-in
  limits. No code is asked for. After the password check the organization is
  locked, and the admin's status and permissions are read again.
- **The temporary password is two words and a two-digit number**, such as
  `mango-river-42`: 1,295 words, about 150 million combinations. The words are
  the EFF Short Wordlist 1 by the Electronic Frontier Foundation (CC BY),
  without `yo-yo`, whose hyphen is the separator.
- **It is valid for 7 days, stored as an Argon2id hash and shown once.** It
  opens no session. It leads to a login challenge of 15 minutes, in which the
  user chooses a password of at least 8 characters that differs from it. The
  authenticator steps of ADR 0015 follow as after any sign-in. Choosing has a
  limit of its own, five tries in five minutes per user, apart from the
  sign-in limits.
- **A new temporary password, a deactivation and a reactivation** end the
  user's sessions and any sign-in in progress. The authenticator and its
  recovery codes stay. A new temporary password does not reactivate anyone.
  Deactivating an inactive user, or reactivating an active one, changes
  nothing.
- **An open page notices that its session ended.** The server refuses the next
  request at once. The page then leads to sign-in: when any request is
  refused, when the window gets the focus, and otherwise within about 5
  seconds, because a visible page asks that often.
- **A stale form cannot undo a role change.** An edit sends
  `expected_role_keys`, the roles the form was opened with. If the user's
  roles differ by now, the answer is `user.changed` (409) and the page loads
  the user again. Name, username and email address are not compared.
- **Lock order:** organization, user, login challenge, sessions. The MFA
  credential comes between user and challenge where it is locked. The
  organization and the user are locked `FOR NO KEY UPDATE`. Every insert that
  refers to a row takes `KEY SHARE` on it, which `FOR UPDATE` blocks: a
  sign-in that holds its challenge and inserts its session could deadlock with
  a change that holds the user and deletes that challenge. A new username still
  raises the user's lock to `FOR UPDATE`: Postgres does that for an update of
  a column with a unique index.
- **Every change is audited** with the admin, the user, the roles before and
  after and, for a creation or an edit, the names of the changed fields. No
  passwords and no email addresses.

## Rejected alternatives

- **A one-time link.** The admin would never hold a working password, but the
  owner wanted something to hand over.
- **Always `password` as the first password.** The code is public, so anyone
  who knows a username could take the account first.
- **Asking for a code with every change.** A code works only once and a new
  one takes up to 30 seconds, which makes adding several users slow.
- **Deleting users.** The audit log and evaluations point to them, so a user
  who leaves is deactivated.
- **`FOR UPDATE` on the user row.** It can deadlock with a sign-in.
- **Keeping the typed text after `user.changed`.** It could undo another
  admin's change unseen.

## Consequences

- **A role key can carry rights that the comparison does not see.** Pipeline
  stages name the roles that may move an application. An HR Admin can create a
  user with such a role, such as `hiring_manager`, sign in with the temporary
  password and act there. The audit log shows it.
- With `role.manage`, an admin can give a new temporary password and sign in
  as someone with equal or fewer privileges. If that account has an
  authenticator, the code is still asked for. The audit log shows the new
  password, and the person notices that their old one no longer works.
- **Some requests that meet can deadlock.** A change on the account page can
  meet a reset or deactivation of the same user while that user has a second
  session. A reset or deactivation of an admin can meet any change to users
  that this admin is making, because their request holds its session row
  (`last_seen_at`) while it waits for the organization's lock. Two admins who
  deactivate or reset each other are one case. Postgres ends one request,
  which answers with the retryable 503 `dependency.database_conflict`, or it
  is refused as signed out.
- "Already taken" can reveal that another organization uses a username.
- There is no email, so the admin hands the temporary password over. A
  password that was not noted down cannot be shown again.
- Going back to migration `0009` drops the expiry. A temporary password, even
  an expired one, then works as an ordinary password. The previous image does
  not start on the newer schema, because its migration step fails. The old
  code started without that step would ignore the expiry, too.
- The MFA setting per user and resetting MFA from the page came later, with
  ADR 0018.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
