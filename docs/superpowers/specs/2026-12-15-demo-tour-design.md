# Guided demo tour: design

Date: 2026-12-15
Status: approved by the owner on 2026-12-15

## Intent

`nix run .#demo` and `nix run .#dev` look the same today: both show the
project with sample data. The demo becomes the place where someone who has
never seen OpenFlow learns it, by doing the work of a hiring team step by
step. Afterwards dev or prod holds no surprises.

**For:** people seeing OpenFlow for the first time, such as HR staff or
someone reviewing the project (my reading; the owner was shown it and did
not object).

## What separates the commands

| | `nix run .#demo` | `nix run .#dev` | `nix run .#prod` (later) |
|---|---|---|---|
| For | Learning what OpenFlow does | Changing the code | Real hiring |
| Runs | The finished build, with the tour | Live source, hot reload | The finished build, no tour |
| Address | http://localhost:8080 | http://localhost:5173 | Set by the operator |
| Data | Sample data in `.demo-data` | Sample data in `.pgdata` | The organization's own |
| Email | Local inbox, 30% of sends fail on purpose | Local inbox | Really sent |

The README opens with this table (with `prod` marked as planned), the
terminal banner of each command says in one sentence what it is for, and
the last page of the tour repeats it.

## Goals

- A first-time visitor can finish the tour without reading the README.
- They perform each action themselves in the real pages, and a step is
  ticked only when it really happened.
- Every feature phase 1 to 3 shipped with a screen has a step.
- A later phase adds its feature by adding one step.

## Non-goals

- No tour in prod, and no new product features for the tour's sake.
- No progress shared between browsers.
- No translation, video or sound.

## Anti-goals

- Tour code that weakens the product: no login bypass, no extra
  permission, no demo table in the database.
- A visitor stuck on a step. Every step can be skipped, and the tour can
  be closed and reopened.

## Approaches

1. **In the web app (chosen by the owner).** A panel checks steps with the
   requests the pages already make. The server gains one off-by-default
   setting. Progress is kept per browser, and the tour cannot look into
   the Mailpit inbox.
2. **Tracked by the server.** Progress follows the visitor and more can be
   checked, but a demo-only table and routes would ship in the product.
3. **Dropped:** a README walkthrough (cannot check anything), and a tour
   library (a dependency that still leaves the checks and the user
   switching to us).

## What the visitor sees

**Login page (demo only).** Above the form, a card: "New here? Take the
tour", what it covers, about how many steps, and **Start the tour**. The
button signs in as the recruiter and opens the jobs page. Below it, the
sample accounts as buttons that fill in the form, for exploring freely.

**The panel.** Docked at the left of every page, beside the content and
never on top of it. On a narrow screen it sits above the content. It can
be collapsed to one line.

```
┌ OpenFlow - Demo A ─────────── bell  Recruiter  Logout ┐
│┌ Tour · 2 of 11 ─────┐ ┌ Applied ─┐ ┌ Initial eval. ─┐│
││ Move an applicant   │ │ Maria S. │ │ Jose R.        ││
││ You are: Recruiter  │ │          │ │                ││
││ Open Maria Santos   │ │          │ │                ││
││ and move her to     │ │          │ │                ││
││ Initial evaluation. │ │          │ │                ││
││ Why it matters: ... │ │          │ │                ││
││ [Take me there]     │ │          │ │                ││
││ [Back] [Skip]       │ │          │ │                ││
│└─────────────────────┘ └──────────┘ └────────────────┘│
└───────────────────────────────────────────────────────┘
```

- A finished step shows a check mark, one sentence on what just happened,
  and **Next**. It does not jump ahead by itself.
- A step for another user shows **Continue as Evaluator** first.
- **All steps** lists every step and opens any of them.

## The steps

| # | Feature | As | The visitor does | Ticked when |
|---|---|---|---|---|
| 1 | Jobs and the board | Recruiter | Opens the DepEd Teacher I job | That board is open |
| 2 | Moves | Recruiter | Moves Maria Santos to Initial evaluation | Her history has that move |
| 3 | Email | Recruiter | Opens the inbox to see her acknowledgement | The inbox link was used |
| 4 | Gates | HR admin | Tries to move her to Assessment | The server refused it because of the gate |
| 5 | Forms | Evaluator | Marks every criterion Qualified and saves | Their evaluation is stored |
| 6 | Gates, history | HR admin | Moves her to Assessment and reads the history | Her history has that move |
| 7 | Documents | Hiring manager | Moves Luis Garcia to Appointment and previews the PDF | The document exists and its preview was opened |
| 8 | Notifications | Evaluator | Opens Yuki Tanaka's notification from the bell | It is marked read |
| 9 | Background jobs | HR admin | Opens the attempts of a job on Operations | An attempt history was opened |
| 10 | Roles and teams | Evaluator 2 | Sees no jobs, with the same role as step 8 | The jobs page is open as this user |
| 11 | Organizations | Recruiter of Demo B | Opens the address of Maria's application in Demo A | The server answered "not found" |

A closing page follows: what was covered, the table above, and links to
explore freely.

Rules that keep it from getting stuck:
- **Past is done.** If the data shows a step already happened, or was
  overtaken, it counts as done. Example: the HR admin overrides the gate
  in step 4, which moves Maria on and makes step 5 impossible.
- **Background work.** Emails and the PDF arrive after a moment. The
  current step checks every 3 seconds and says "Working on it" meanwhile.
- **Failures are random.** Step 9 explains retries and asks the visitor to
  look for a job with more than one attempt. Any job ticks it, because a
  run can have no failures.
- **Missing sample data** (an old `.demo-data`, or an account that cannot
  sign in): the panel says so and shows the reset command.

**Starting over.** The steps change the data, so a fresh start is Ctrl-C,
`rm -rf .demo-data`, `nix run .#demo`. The closing page and the README say
so. Progress belongs to one set of sample data: after a reset the tour
starts at step 1 by itself.

## How it works

- **Setting.** `DEMO_TOUR` (default false). `nix run .#demo` sets it; a
  developer can use `env DEMO_TOUR=true nix run .#dev`.
- **Server.** `GET /api/demo`, public, returns the sample password and the
  inbox address. The route is registered only when `DEMO_TOUR` is true;
  otherwise it answers 404 like any unknown address, and the web app shows
  no tour.
- **Web.** `features/tour/` holds the panel, the progress (in
  `localStorage`) and one list of steps: text, user, link and check.
  Checks use the existing queries and query keys, so a check also
  refreshes the page. What no query shows (a refused move, an opened
  preview) is observed in the shared API client, which can tell a
  listener about each answered request. The existing pages do not know
  about the tour.
- **Switching users.** Log out, clear every cached query, log in with the
  sample password through the normal endpoint. The login page uses the
  same function, which also fixes a known leftover: after a session
  expires, a different user signing in on the same tab could briefly see
  the previous user's cached data.

## Security principles

| Principle | How it is met |
|---|---|
| Least privilege, need to know | The tour has no rights of its own; each check runs as the signed-in sample user |
| Zero trust | Switching users is a real login; every request is authorized as always |
| Separation of duties | Not affected; steps 4 to 6 show evaluation and decision done by different people |
| Role-based access | Steps 4 to 10 teach it |
| Just-in-time access, MFA | Not built yet. When MFA arrives, the sample accounts need an answer in that phase's design |

A public route that returns a password is acceptable only for throwaway
local data. So with `DEMO_TOUR=true` the server refuses to start unless
every address in `ALLOWED_ORIGINS` is localhost. The deployment files never
set it.

## Verification

- **Server:** the route is missing by default and present with the
  setting; startup fails with a non-local origin or without a password; a
  test pins every sample name, stage and account the steps rely on, so a
  change to the sample data fails there and not in front of a visitor.
- **Web:** one test per step for "not yet" and "done"; overtaken steps;
  skip, back, collapse and reopen; progress reset for new data; switching
  users clears the cache; no tour when the route answers 404.
- **Whole tour:** a server test performs the eleven actions through the
  API as the same users and expects the same results.
- **Manual (owner):** walk through the tour in `nix run .#demo`, check the
  layout, and confirm `nix run .#dev` shows no tour.

## Calls I made (please check)

- The panel is docked at the left, because the application panel already
  uses the right side.
- Steps never advance by themselves, so the explanation can be read.
- The tour needs no new dependency.
- The document step uses Luis Garcia and not Maria. He already waits in
  Ranking, which saves three moves that teach nothing new.
- Resetting stays a typed command. A reset button would need a route that
  deletes data.

## Left to the builder

- The exact wording of the steps, in plain language.
- Component split, colours and spacing, within the existing style.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
