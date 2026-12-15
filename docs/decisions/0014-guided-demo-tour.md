# 0014. Guided demo tour: in the web app, off unless `DEMO_TOUR` is set

Date: 2026-12-15
Status: Accepted

## Context

`nix run .#demo` and `nix run .#dev` showed the same thing: the project
with sample data. A first-time visitor had no guide through the features
phases 1 to 3 shipped. The tour must teach by doing, tick a step only
when it really happened, and never weaken the product: no login bypass,
no extra permission, no demo table.

## Decision

- **The tour runs in the web app; the server keeps no progress.** Steps
  are plain data (text, user, link, check). Progress lives in
  `localStorage`, one set per set of sample data. Checks are pure
  functions over queries the pages already make, so a check also
  refreshes the page.
- **One setting, one public route.** `DEMO_TOUR` (default false) is set
  only by `nix run .#demo` (`demoEnv`). `GET /api/demo` is public and
  returns the sample password and the inbox address. It is registered
  only when the setting is on; otherwise it answers 404 like any unknown
  path and the web app shows no tour. Deployment files never set it.
- **A public password route is only for local data.** With `DEMO_TOUR`
  on, the server refuses to start unless every `ALLOWED_ORIGINS` entry is
  `localhost`, `127.0.0.1` or `::1`, at least one origin is configured (an
  empty list would pass the check trivially), and `DEMO_PASSWORD` is set. The guard
  checks the configured origins, not the address the server binds to: it
  catches a deployment configured for a real host, but not a local server
  exposed some other way. It is a safeguard against a mistaken
  configuration, not a security boundary.
- **A response observer in the shared API client.** `subscribeToResponses`
  tells listeners about each answered request (method, path, status, error
  code). Steps use it for what no query shows: a move refused by a gate
  (`move.gate_failed`), an opened PDF preview, job attempts and the other
  organization's 404. Reading the query cache
  was not enough because the pdf.js preview fetches the file itself and
  never goes through the cache. A listener that throws affects neither the
  request nor other listeners.
- **Progress survives blocked storage.** `saveProgress` keeps a module-level
  copy of the last progress. It is used only when the last save failed or
  reading storage throws; working storage stays the truth. Without it, a
  user switch (which remounts the panel) would restart the tour.
- **Switching users is a real login.** Log out, log in with the sample
  password through the normal endpoint, then `startSession`. Every request
  stays authorized as always; the tour has no rights of its own. The login
  page uses the same function, which also fixes a leftover: a different
  user signing in on the same tab could briefly see the previous user's
  cached data.
- **The old user's data is cleared in place, not after navigation.**
  `forgetSession` removes inactive queries and resets the mounted ones
  without refetching, then `startSession` sets the new `me` and refetches
  what is mounted. The first design navigated to `/login` and called
  `queryClient.clear()`, but React commits the unmount after `navigate`
  resolves, so `clear()` stranded observers that still held the old data.
- **One narrow exception, `meta.keepAcrossSessions`.** A query marked with
  it survives a session change. Only the `/api/demo` query uses it: it is
  about the server, not the user, and the panel must not blank during a
  switch.
- **A failed switch ends on the login page.** If the logout succeeded and
  the login (or the preparation after it) failed, nobody is signed in. The
  app forgets the session and shows the message, with the reset command
  when the sample data is missing, on the login card. If the preparation
  fails after a successful login, the app logs out again, so the screen
  and the server never disagree about who is signed in.

## Rejected alternatives

- **Tracking progress on the server.** Progress would follow the visitor
  and more could be checked, but it needs a demo-only table and routes in
  the product.
- **A tour library.** A new dependency that still leaves the checks and
  the user switching to us.
- **A README walkthrough.** It cannot check anything.
- **Reading the query cache only.** It cannot see a refused move or the
  PDF preview.
- **Navigating to `/login` and then clearing the cache.** It races with
  React's commit, as above.
- **A reset button.** It would need a route that deletes data. Starting
  over stays a typed command: Ctrl-C, `rm -rf .demo-data`,
  `nix run .#demo`.

## Consequences

- The tour checks only what the signed-in sample user can read. It cannot
  see the Mailpit inbox, so the email step ticks when the inbox link is
  used.
- Progress is per browser. After a reset of `.demo-data` the tour starts at
  step 1 by itself.
- `server/tests/test_demo_tour.py` pins every sample name, stage key and
  button name the steps rely on and runs the eleven actions through the
  API, so a change to the sample data fails there and not in front of a
  visitor. A later phase adds its feature by adding one step.
- The sample accounts have no second factor: the demo runs with
  `MFA_REQUIRED=false`. The tour cannot switch to a sample account that has
  an authenticator and says so ([ADR 0015](0015-multi-factor-sign-in.md)).
- A server started with `DEMO_TOUR` on, with local origins, publishes the
  sample password to anyone who can reach it. Every sample account is
  throwaway local data.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
