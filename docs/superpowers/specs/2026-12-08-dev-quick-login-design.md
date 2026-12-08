# Dev Quick Login Design

## Intent and why

While OpenFlow is still being built, the owner logs in often and switches between the six demo roles to compare views. Typing `<role>@demo-a.test` and the demo password every time slows that down. One click should fill in the credentials.

## Goals

- On the login page in `nix run .#dev` (the Vite dev server on :5173), a "Dev quick login" row has one button per demo role:
  - Owner
  - HR admin
  - Recruiter
  - Hiring manager
  - Evaluator
  - Viewer
- A click fills the email (`<role_key>@demo-a.test`) and the password. The user still clicks **Sign in**.

## Non-goals

- Auto-submitting the form.
- Quick login in `nix run .#demo` or in production builds.
- Changing the application panel's move buttons.

## Anti-goals

- **The demo password or demo emails in any built bundle.** That covers the demo and production builds.
- **A button that logs nobody in.** Production has no demo users.

## Constraints

- The project rules apply: centralized modules, comments, and 4-space indent.
- The password stays in one place: `nix/dev-env.nix` (`appEnv.DEMO_PASSWORD`).

## Approaches

- **Vite `import.meta.env.DEV` gate (chosen).**
  - The row renders only on the dev server.
  - Vite replaces `import.meta.env.DEV` with `false` in builds, and the code is dropped.
  - The password reaches Vite as `VITE_DEMO_PASSWORD`, which nix sets from `DEMO_PASSWORD`.
  - If the variable is unset, the row is hidden.
- **Server setting plus API endpoint.** This would be needed only to show the buttons in the built demo. The owner chose dev only, so it's rejected.
- **Hard-coding the password in the web source.** It duplicates the nix value and can drift. Rejected.

## Decided

- The buttons only fill the fields. The owner clicks Sign in.
- Dev only.
- The work goes on its own branch and PR from `main` (`feat/dev-quick-login`).

## Left to the builder

- The row's styling, which should match the login card.
- The role list lives as a constant next to the login page. Labels mirror the preset names.

## Verification

- Vitest: clicking a role button fills both fields and sends no request. The row is hidden when `VITE_DEMO_PASSWORD` is unset.
- `npm run build` then `grep -r "demo-a.test" dist/` finds nothing.
- typecheck and lint stay clean.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
