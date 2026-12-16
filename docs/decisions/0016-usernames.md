# 0016. Staff sign in with a username

Date: 2026-12-16
Status: Accepted

## Context

Staff signed in with their email address, so nobody could have an account
without one. The app never sends staff an email: notifications are in the
app. The owner wants to create users who have no address.
Design: `docs/superpowers/specs/2026-12-15-user-management-design.md`.

## Decision

- **Every user has a username, and only that signs them in.** It is compared
  without regard to upper and lower case. Wrong attempts count per username,
  however it is typed.
- **Unique in the whole installation.** The sign-in page does not ask for the
  organization, so a name must belong to one account only.
- **Existing users keep what they type.** Migration `0009` copies their email
  address into the username.
- **New names** have 3 to 64 characters: letters, digits, `.`, `_`, `-` and
  `@`. Only ASCII, so a look-alike letter cannot imitate another name. The
  rule is checked when a name is chosen, not at sign-in and not in the
  database, because carried over addresses may contain other characters.
- **The email address is optional contact information.** It may repeat, and
  the signed-in user's data no longer contains it.

## Rejected alternatives

- **Username or email at sign-in.** An address may repeat now, so it could
  not say which account is meant.
- **Names that are unique per organization.** The sign-in page would have to
  ask for the organization first.
- **Short names made from the addresses**, such as `ada` from `ada@x.test`.
  Two organizations can have the same one, and everyone would have to be told
  their new name.

## Consequences

- "Already taken" can reveal that another organization uses a name, as it did
  with email addresses.
- The commands changed: `create-org --owner-username` (with an optional
  `--owner-email`) and `reset-mfa --username`.
- Programs that call `/api/auth/login` must send `username` instead of
  `email`.
- An authenticator set up earlier keeps its old label and keeps working.
- Going back to migration `0008` makes every username the email address
  again. Sign-in keeps working, but contact addresses that differ from the
  username are lost.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
