# Dev Quick Login Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On the Vite dev server only, the login page gets one button per demo role. A click fills in that role's email and the demo password, and the user still clicks Sign in.

**Architecture:**
- A small `DevQuickLogin` component renders the buttons.
- `LoginPage` mounts it only when `import.meta.env.DEV` is true, so Vite drops the code from builds.
- It fills the fields through react-hook-form's `setValue`.
- The password comes from `import.meta.env.VITE_DEMO_PASSWORD`. Nix sets that from the existing `DEMO_PASSWORD`.

**Tech Stack:** React, react-hook-form, Vite env, Vitest + Testing Library, Nix.

**Spec:** `docs/superpowers/specs/2026-12-08-dev-quick-login-design.md`

## Global Constraints

- **Gate:** dev only (`import.meta.env.DEV`). Neither `demo-a.test` nor the password may appear in `web/dist` after `npm run build`.
- **Fill only:** the buttons fill the fields and never submit.
- **Emails:** `<role_key>@demo-a.test`, for role keys `owner`, `hr_admin`, `recruiter`, `hiring_manager`, `evaluator` and `viewer`.
- **Labels:** Owner, HR admin, Recruiter, Hiring manager, Evaluator, Viewer.
- **No duplicated password literal:** `VITE_DEMO_PASSWORD = DEMO_PASSWORD` inside `appEnv` in `nix/dev-env.nix` (a `rec` set or a `let`).

## Review Focus

1. **A production build includes the dev code.** This would happen if the gate were a runtime value instead of `import.meta.env.DEV`. Check: build and grep (Task 1, step 6).
2. **`VITE_DEMO_PASSWORD` is missing**, for example when someone runs `npm run dev` outside nix. The row is hidden instead of filling an empty password. Test: `hides quick login without a demo password`.
3. **Filled values bypass validation.** If the fields were filled outside react-hook-form, its zod schema wouldn't see them on submit. Use `setValue(..., { shouldValidate: true })`. Test: fill, then click Sign in, and a login request is sent with the filled values.

---

### Task 1: Dev quick-login buttons

**Files:**
- Create: `web/src/features/auth/DevQuickLogin.tsx`
- Modify:
  - `web/src/features/auth/LoginPage.tsx`: mount the component under the form when `import.meta.env.DEV` holds.
  - `web/src/features/auth/LoginPage.test.tsx`
  - `nix/dev-env.nix`: add `VITE_DEMO_PASSWORD` to `appEnv`.
  - `README.md`: one line under the dev section.

**Interfaces:**
- Produces:
  - `DEV_QUICK_LOGIN_ROLES: ReadonlyArray<{ key: string; label: string }>`.
  - `DevQuickLogin({ password, onPick }: { password: string | undefined; onPick: (email: string, password: string) => void })`. It renders nothing when `password` is empty or undefined.

- [ ] **Step 1: Write failing tests** in `LoginPage.test.tsx`. Use `vi.stubEnv("VITE_DEMO_PASSWORD", "pw-test")`; Vitest runs with `DEV` true.
  - `quick login fills email and password without submitting`: click "HR admin". The Email field equals `hr_admin@demo-a.test`, the Password field equals `pw-test`, and no fetch call was made.
  - `quick login then sign in submits the filled credentials`: the login request body has that email and password.
  - `hides quick login without a demo password`: with `vi.stubEnv("VITE_DEMO_PASSWORD", "")`, no "Dev quick login" region is rendered.
  - `renders one button per demo role`: six buttons with the labels from Global Constraints.
- [ ] **Step 2:** Run `nix develop -c bash -c 'cd web && npm test -- --run src/features/auth'`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement `DevQuickLogin` and mount it in `LoginPage`.
  - Mount it with `{import.meta.env.DEV && <DevQuickLogin password={import.meta.env.VITE_DEMO_PASSWORD} onPick={...} />}`.
  - `onPick` calls `setValue("email", ..., { shouldValidate: true })` and the same for `password`.
  - The buttons are `type="button"`, so they never submit.
  - The row is a `<section aria-label="Dev quick login">` with a small heading.
- [ ] **Step 4:** In `nix/dev-env.nix`, set `VITE_DEMO_PASSWORD` from `DEMO_PASSWORD` inside `appEnv`, without repeating the literal.
- [ ] **Step 5:** Run `npm test -- --run`, `npm run typecheck` and `npm run lint`. Expected: all pass.
- [ ] **Step 6:** Run `cd web && npm run build && ! grep -rl "demo-a.test" dist/`. Expected: the build succeeds and the grep finds nothing. Also run `nix flake check`; it passes.
- [ ] **Step 7:** Manual check: `nix run .#dev` shows the row on http://localhost:5173/login, and clicking Owner fills the fields.
- [ ] **Step 8: Commit** `feat(web): add dev-only quick login buttons`.
