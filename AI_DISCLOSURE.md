# AI disclosure

OpenFlow is built with AI coding agents (Claude Code, Anthropic Claude models).
They write the specs, plans, code, tests, migrations, configuration and docs.
The repository owner directs the work, makes the decisions, reviews every pull
request, and takes full responsibility for what is merged. Once merged, the
code is held to the same security and quality standards as hand-written code.

## Where it is disclosed

- **Pull requests:** every description has an `## AI Disclosure` section (see
  `.github/pull_request_template.md`) with a note on how AI was used. The
  review checkbox is ticked by the repository owner, not by an agent.
- **ADRs and design docs:** new ones in `docs/decisions/` and
  `docs/superpowers/` carry an `## AI Assistance` section.
- **Commits:** AI-written commits carry a `Co-Authored-By` trailer naming the
  model.
- **Agent sessions:** the Claude Code sessions that produced the work are
  listed below. Commits and pull requests do not link them.

## How AI output is checked

- Changes land only through pull requests; nothing is pushed to `main`
  directly.
- Each task is implemented test-first, then a separate agent reviews it for
  spec compliance and code quality. A whole-branch spec review runs before
  the pull request opens.
- Automated checks: `pytest` (including row-level-security isolation tests
  against a real PostgreSQL), `ruff`, `pyright`, `vitest`, `tsc`, `eslint`,
  and `nix flake check`, which CI runs on every pull request.
- Decisions made during implementation are recorded as ADRs in
  `docs/decisions/`. Mistakes caught in review are listed in each phase's
  retro note there.

## Agent sessions

| Date | Session | Work |
|---|---|---|
| 2026-12-01 | https://claude.ai/code/session_011MzDBrWcvp6ufGeBQqFJTq | Phase 1 foundation (PR #1) and this AI disclosure (PR #2) |
| 2026-12-01 | https://claude.ai/code/session_011MzDBrWcvp6ufGeBQqFJTq | Phase 2 engine: subagent-driven implementation of the phase 2 plan (engine, migration, API, frontend, ADRs), per-task reviews, fix waves, Playwright manual check |
| 2026-12-04 | https://claude.ai/code/session_011MzDBrWcvp6ufGeBQqFJTq | One-command run: nix run .#dev / .#demo, repeatable seed-demo, README |
| 2026-12-05 | https://claude.ai/code/session_011MzDBrWcvp6ufGeBQqFJTq | Phase 3 design and slice 3a error taxonomy |
| 2026-12-08 | https://claude.ai/code/session_011MzDBsWARQ5GiH1hQnyaWM | Phase 3b outbox and worker: plan, subagent-driven implementation (outbox tables and claim functions, worker with LISTEN/NOTIFY and kill-test, jobs-queue ops API and Operations page, OrgCache), per-task reviews and fix rounds |
| 2026-12-08 | https://claude.ai/code/session_011MzDBsWARQ5GiH1hQnyaWM | Phase 3c email: plan, subagent-driven implementation (seed templates and validation, message_templates/email_mock_deliveries, sandboxed rendering, smtp/mock_api/flaky backends, send_email handler, email kill-test, Mailpit in dev/demo), per-task reviews and fix rounds |
| 2026-12-11 | https://claude.ai/code/session_011MzDBsAHL3QgTzcFA4yK9K | Phase 3d documents: subagent-driven implementation of plan 2026-12-11-phase-3d-documents (seed DOCX, documents table, render/convert/store, worker handler, API, pdf.js preview, deploy) |
| 2026-12-15 | https://claude.ai/code/session_011MzDBrpopGF4hbYwynqLm9 | CI workflow (PR #9); phase 3e notifications: plan, inline test-first implementation (notifications table, notify_role and remind_after_days handlers, API, header bell, demo data), ADR 0013, phase 3 retro, whole-branch spec review |
| 2026-12-15 | https://claude.ai/code/session_011MzDBrpopGF4hbYwynqLm9 | Guided demo tour: design, plan, subagent-driven implementation with per-task reviews (server route, user switching, steps, panel, whole-tour test, docs) |
| 2026-12-15 | https://claude.ai/code/session_011MzDBrpopGF4hbYwynqLm9 | Multi-factor sign-in: design, plan, subagent-driven implementation with per-task reviews and mutation checks (settings and secrets, tables, per-request check, sign-in steps, recovery codes and lock, reset-mfa, login page), ADR 0015 |
| 2026-12-15 | https://claude.ai/code/session_011MzDBrpopGF4hbYwynqLm9 | Account security page: design of the organization's MFA choice, plan, inline test-first implementation with mutation checks (second-factor check shared, setup kept on the session, routes, page), whole-branch spec review |
| 2026-12-16 | https://claude.ai/code/session_011MzDBrpopGF4hbYwynqLm9 | User management with MFA per user: design. Usernames: plan, inline test-first implementation with mutation checks (migration, sign-in, commands, page), ADR 0016, whole-branch spec review |
| 2026-12-23 | local session, no link | Port check for the launchers: subagent-driven implementation of task 9 of the users plan, with a review, one fix round and mutation checks |
| 2026-12-23 | local session, no link | User management: subagent-driven implementation of the users plan with per-task reviews, fix rounds and mutation checks (temporary password and its sign-in step, routes, list, create and edit pages), ADR 0017 |
| 2026-12-30 | local session, no link | MFA per user: plan, inline test-first implementation (setting on the user, Reset MFA, the first owner's question, forms), ADR 0018, whole-branch review |

Format based on https://ai-disclosure.trueberryless.org/.
