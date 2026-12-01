# AI disclosure

OpenFlow is developed with AI coding agents ("vibe-coded"). Treat the code
accordingly: it is reviewed and tested, but no human wrote it line by line.

## Who does what

| Role | Done by |
|---|---|
| Product direction, scope, priorities | The repository owner |
| Specs, plans and design decisions | Drafted by AI agents; approved or decided by the repository owner |
| Code, tests, migrations, configuration, docs | Written by AI agents (Claude Code, Anthropic Claude models) |
| Code review | AI review agents per task, plus a whole-branch spec review; the repository owner reviews and merges every pull request |
| Pushes and merges | Approved by the repository owner each time |

## How the output is checked

- Every change lands through a pull request; nothing is pushed to `main`
  directly.
- Each task is implemented test-first and reviewed by a separate agent for
  spec compliance and code quality before it counts as done.
- The automated checks run on every change: `pytest` (including
  row-level-security isolation tests against a real PostgreSQL), `ruff`,
  `pyright`, `vitest`, `tsc`, `eslint`, and `nix flake check`.
- Decisions made during implementation are recorded as ADRs in
  `docs/decisions/`, and mistakes caught by reviews are listed in each
  phase's retro note there.

## Commits and pull requests

AI-written commits carry a `Co-Authored-By` trailer naming the model.
Pull request descriptions include an "AI disclosure" section.
