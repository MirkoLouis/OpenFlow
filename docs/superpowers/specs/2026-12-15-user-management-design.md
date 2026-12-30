# User management with MFA per user: design

Status: approved by the owner on 2026-12-15.

## Why

OpenFlow is a template: the people who run it shape it in the app. Today
users exist only through `openflow create-org` and the demo data. An owner
cannot add a colleague, see who can do what, or decide who needs multi-factor
sign-in (MFA).

This replaces "Organization's choice" in `2026-12-15-mfa-design.md`. The
owner asked for a list of all users with an MFA setting for each, instead of
one switch for the organization.

## Goals

- See every user with roles, privileges and MFA state.
- Create a user in three steps, and edit one with the same form.
- Decide per user whether MFA is required.
- Sign in with a username. No staff member needs an email address.

## Not included

- Creating or editing roles (phase 4).
- Inviting by email, importing users, deleting users. A user who leaves is
  deactivated, because the audit log and evaluations point to them.
- Changing one's own password later. An admin can give a new temporary one.
- Candidates. They do not sign in, and their email address is unaffected.

## What people see

```
Users                          [Search]  [x] Active only      [Create user]
┌──────────────────┬───────────┬──────────────────────┬─────────────┬──────┐
│ User             │ Roles     │ Privileges           │ MFA         │      │
├──────────────────┼───────────┼──────────────────────┼─────────────┼──────┤
│ Ada Cruz         │ Owner     │ All 40 · show        │ On          │      │
│ ada              │           │                      │             │      │
│ Ben Reyes        │ Recruiter │ 18 of 40 · show      │ Required,   │ Edit │
│ ben.reyes        │           │ Can export data      │ not set up  │      │
│ Cora Lim         │ Evaluator │ 5 of 40 · show       │ Not required│ Edit │
│ cora  (new)      │           │                      │             │      │
└──────────────────┴───────────┴──────────────────────┴─────────────┴──────┘
```

"Show" opens the full list of privileges by area, each with its scope. The
numbers are examples. "New" marks someone who still has a temporary password.

```
1 Account              2 Setup                        3 Confirm
┌───────────────────┐  ┌───────────────────────────┐  ┌──────────────────────┐
│ Name              │  │ Roles                     │  │ Ben Reyes, ben.reyes │
│ Username          │  │ [ ] HR Admin              │  │ Recruiter            │
│ Email (optional)  │  │ [x] Recruiter             │  │ Can export data      │
│                   │  │ [ ] Evaluator …           │  │ MFA: required        │
│                   │  │ MFA                       │  │                      │
│                   │  │ (•) Follow the roles      │  │ Your password  [   ] │
│                   │  │     (now: required)       │  │                      │
│                   │  │ ( ) Required              │  │ [Back] [Create user] │
│                   │  │ ( ) Not required          │  │                      │
└───────────────────┘  └───────────────────────────┘  └──────────────────────┘

Then, once:  Temporary password for ben.reyes:  mango-river-42   [Copy]
             They choose their own at the first sign-in. Valid for 7 days.
```

**Edit** shows steps 1 and 2 as one form, with three separate actions: New
temporary password, Reset MFA, and Deactivate (or Reactivate).

## Rules

### Usernames
- 3 to 64 characters: letters, digits, `.`, `_`, `-` and `@`. Upper and lower
  case count as the same.
- Unique in the whole installation, because the sign-in page does not ask for
  the organization. "Taken" can therefore reveal that another organization
  uses a name, as with email addresses today.
- **Existing users keep signing in as before:** their username starts as
  their email address, and can be changed on the Edit page.
- Email becomes optional and is only contact information. It is not used for
  signing in, so it no longer has to be unique. The app sends staff no email
  today.
- `create-org` and `reset-mfa` take `--username`.

### Temporary password
- Two random words and a two-digit number. There are over 100 million
  combinations, and the sign-in limit allows 5 wrong attempts per 5 minutes,
  about 10,000 in the 7 days. It is stored only as a hash and shown once.
- It opens no session. It only leads to "choose your own password", then to
  the MFA setup if required. This uses the existing login challenge.
- The new password needs at least 8 characters and must differ from the
  temporary one. Once it is chosen, the temporary one no longer works.
- After 7 days the sign-in fails like any wrong password. An admin can give a
  new one, which also signs the user out everywhere.

### Who may do what
- **Seeing the list** needs a new permission, "View users". Owner and HR
  Admin get it, as does every existing role that can invite, deactivate or
  manage roles. Viewer does not.
- **Creating** needs `user.invite`, **deactivating** `user.deactivate`.
  **Editing, a new temporary password, resetting MFA** and the MFA setting
  need `role.manage`.
- **Nobody hands out more than they have.** A role can be assigned only if
  every privilege in it, at its scope, is one the admin has too. The same
  comparison decides whom they may change: an HR Admin cannot edit, reset or
  deactivate an Owner.
- **Nobody changes their own roles or deactivates themselves.** Someone else
  has to.
- **The last active Owner stays.** The check locks the organization's row, so
  two admins cannot remove the last two at the same moment.
- **Every change to a user asks for the admin's own password** (step-up
  authentication), under the same limits as the sign-in. It does not ask for
  a code (owner's decision, 2026-12-16): a code works only once and a new one
  takes up to 30 seconds, which makes adding several users slow. The account
  page still asks for both.

### MFA per user
- **Follow the roles** (default): required while the user holds a permission
  in `MFA_REQUIRED_PERMISSIONS`. It adapts when the roles change.
- **Required** or **Not required** hold whatever the roles are.
- Checked on every request, so a change applies from the next one. Someone
  who now needs MFA and signed in without it signs in again and sets it up.
- **An admin cannot set up MFA for someone else**, because the code belongs
  on that person's phone. "Reset MFA" removes a lost authenticator.
- **Nobody changes their own setting or resets their own MFA** (owner's
  decision, 2026-12-30). With a single owner, the answer from the first
  sign-in stays until there is a second admin who can change it.
- "Not required" leaves an existing authenticator in place. The user is still
  asked for a code until they turn it off on their account page.
- **The first Owner is asked once**, at the first sign-in after `create-org`,
  whether their own account requires MFA. Nothing is preselected. This keeps
  the earlier decision that a new installation may start without it.
- Existing users start on "Follow the roles", so nothing changes for them.
- `MFA_REQUIRED=false` still turns the requirement off for a local
  installation.

### Deactivating
- Applies from the next request, and deletes the user's sessions and any
  sign-in in progress, so reactivating brings none of them back.

## Security principles

| Principle | How |
|---|---|
| Least privilege | No role by default; roles only within the admin's own privileges; changes apply on the next request |
| Need to know | Own permission for the list; email address only for those who may see it; no passwords or codes in logs, audit or caches |
| Separation of duties | Nobody changes their own roles; the admin never learns the final password |
| Zero trust | Every route checks its permission, and the server repeats every rule the form shows |
| RBAC, JIT, MFA | Roles as today; just-in-time access follows as its own piece and will use this list; MFA per user |

Every change is audited with who did it, to whom, and the roles or setting
before and after.

**Accepted risks**
- Someone with an admin's open session and their password can change users
  without the admin's phone. The session itself was opened with a code.
- "Privileged roles require MFA" becomes a default that an admin can switch
  off per user. Where they do, a stolen password is enough.
- An admin with `role.manage` can reset MFA and give a new password, and so
  sign in as someone with equal or fewer privileges. They gain no privilege
  but could act under that name. The audit log shows both steps, and the
  person notices that their password no longer works.

## Approaches

**Where the MFA setting lives**
1. **A setting on the user with "follow the roles" as default (chosen).** A
   user who later gets a powerful role is covered without anyone thinking of
   it.
2. A plain yes/no on the user. Simpler, but it goes stale when roles change.
3. One switch per organization, the earlier design. The owner preferred to
   decide per person.

**How a new user gets in**
1. **Random temporary password (chosen by the owner).** Works without email.
2. One-time link. The admin never holds a working password, but the owner
   wanted something to hand over.
3. Always `password`. The code is public, so anyone who knows a username
   could take the account first.

## Delivery

Three pull requests, each usable on its own:

1. **Usernames:** migration, sign-in, commands, demo data and tour.
2. **Users:** list, create, edit, deactivate, temporary password.
3. **MFA per user:** the setting in both forms, Reset MFA, the first Owner's
   question.

Until the third is merged, MFA stays required by role as today.

## Checks that prove it

- An existing user signs in with the same text and password after the
  migration.
- A temporary password opens no protected route, fails after 7 days, and
  fails once a new password is chosen.
- An HR Admin cannot create, promote to, edit, reset or deactivate an Owner
  through the API, whatever the page shows.
- Two simultaneous requests cannot leave an organization without an Owner.
- After a role change, an MFA change or a deactivation, the next request of
  an open session follows the new state.
- A user of another organization is neither listed nor changeable.
- The whole server and web suites and the guided tour test pass.
- The owner checks the pages in the browser.

## Left to the builder

Names of routes, tables and permissions, the word list, and wording that is
not quoted here.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
