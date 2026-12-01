# Phase 2 retro (engine)

Date: 2026-12-01
Scope: Tasks 1-10 on `feat/phase-2-engine` (pipeline definition and
validator, gate interpreter, JSON Schema forms, seed pipelines, engine
tables, jobs/candidates/applications, move service, submissions, job
board and detail, web UI). Baseline 176 tests; 475 server tests passed
after the minor-fix waves, ruff clean, pyright 0 errors.

## What shipped

- Engine package `server/openflow/engine/`: strict Pydantic definition
  models, publish validator (reports all problems at once), pure gate
  interpreter (ADR 0006), form schema checks and submission validation
  (ADR 0007), milestones (ADR 0008).
- Two seed pipelines installed per org by `create_org`: `deped_teacher_1`
  and `tech_software_engineer`.
- Migration `0002_engine`: templates, immutable versions and form
  definitions, jobs, job team, candidates, applications, append-only
  transitions, submissions; RLS, composite FKs and indexes on all of it.
- API: scoped jobs, candidates and applications; `move` with optimistic
  version check, transition check, gate, permission, scope and stage-role
  checks; stage form submissions; job board and application detail;
  `seed-demo` CLI.
- Web: jobs list, board, application panel, schema-driven form renderer.

## What went well

- The pre-flight scan found a plan/spec conflict (waitlist transitions)
  and a gap (composite FKs to users) before any code, and each became a
  ruling.
- One implementer plus an independent reviewer per task again caught every
  Important issue below before the next task built on it.
- Structure tests carried over from phase 1 (`ORG_SCOPED_TABLES`,
  `INSERT_FOR_OTHER_ORG`, route coverage) forced every new table, FK and
  route to be declared.
- Collecting minors in a ledger and fixing them in two waves, before the
  frontend, kept the controller's view of open debt exact.

## What went wrong / what reviews caught

| Issue | Caught by | Fix |
|---|---|---|
| Unresolvable `$ref` in a form passed `check_form_definition` and crashed `validate_submission` | Task 3 review | Collect refs and reject unresolvable ones at publish (`e302f38`) |
| Move leaked `current_version`, `from_stage` and transition details to principals outside `application.view` scope, because the plan checked version and transition before scope | Task 7 review | Ruling 14: scope check right after the row lock, 403 `out_of_scope` (`ae7391a`) |
| Required-error path produced a cross product of messages for multi-name `required` | Wave A | Fixed in `ac3093d` |
| Average of 3.46 rendered as "3.5, needs at least 3.5" | Task 2 review, fixed in wave A | Widen precision until the failure still reads as one (`c43cc75`) |
| Naive vs timezone-aware datetime comparison on job dates returned 500 | Wave B review | Reject naive dates with a 422 (`4b38a37`) |
| Application create and job team replace raced with job changes | Wave B | Lock the job row (`ee63774`) |
| `TRUNCATE` skipped the row-level immutability trigger on versions and forms | Wave B | Statement-level `*_no_truncate` triggers (`8cdb3da`) |
| Failed submissions GET rendered as empty, so a save could overwrite an existing submission | Task 10 review | Surface the load error, block the form (`dfab4bc`) |
| `asRecord` helper duplicated in the web code | Task 10 review | Shared helper (`dfab4bc`) |
| Unknown board stages silently dropped; demo email clash was a raw error | Wave B | Logged; mapped to a demo-exists error (`681670f`) |

Cache note: `get_version` is keyed by `(org_id, version_id)` and filled only
after an RLS-visible SELECT (ruling 5), because a bare version-id key would
let another org read a cached version.

## Deviations from the plan

- Seeds live at `server/openflow/seeds/`, not `server/seeds/` (ruling 4):
  `uv_build` ships only files inside the module, and the image smoke test
  needs them.
- Composite `(org_id, x_id)` FKs for every org-scoped reference including
  users (ruling 2); the plan was silent, project rules require it.
- The `owner` role is not exempt from a stage's `allowed_roles`; the match
  is strict on role keys. Side effect: an owner-only user cannot move or
  submit at stages whose `allowed_roles` exclude `owner` (DepEd
  `initial_eval`, Tech `interview_loop`); they need another role there.
- `form_definitions` has a `title text NOT NULL` column and
  `published_by`/`created_by` are nullable for CLI installs without an
  actor (rulings 6, 7).
- A passing gate never needs the override permission; `gate_overridden` is
  recorded only when a failing gate was overridden (ruling 12).
- DepEd waitlist transitions are `ranking` and `appointment`, not "or to
  hired" (ruling 1).
- The tech demo stops at `interview_loop`: its `job_team` is empty by spec,
  so the later stages are not reachable for a scoped demo user (accepted at
  Task 9).
- `seed-demo` and the move/submit check orders follow rulings 14-15, which
  refine the plan.

## Follow-ups

- Engine models are only shallowly frozen; make them `frozen=True`.
- Move lock is taken before the scope check (ruling 14 order); an
  out-of-scope caller can briefly hold the row lock. Same for submissions.
- `assert_still_blocked` test helper uses a 0.5 s window; lock-wait helper
  counts cluster-wide waiters.
- Cached `LoadedVersion` is mutable.
- `on_enter` actions are validated but not executed (phase 3).
- `file` widget deferred to phase 6; milestone-based reports not built.
- Duplicate `$defs` block across seed forms; `dependentSchemas` is not in
  `NAME_MAP_KEYWORDS`; `$ref` inside `const`/`default` handling relies on
  `DATA_KEYWORDS`.
- Test gaps: board cards narrowing by application scope, team split in the
  demo test, multi-failure check-order tests, GET 403 on submissions, an
  assessment count gate with a failing sample beyond "no submissions".
- Frontend: history key collisions and raw stage keys, "Saved." persisting
  across stage change, server errors on unrendered paths invisible,
  repeated widget registration boilerplate.
- `duplicate_candidate` 409 returns the existing id beyond view scope
  (mandated by the spec).
- Phase 1 follow-ups (migrate job, rate limiter, `last_seen_at` throttling)
  are unchanged.

## Interview story: from an ENUM to an engine

In the earlier RSP project
([MirkoLouis/Recruitment-Selection-Process](https://github.com/MirkoLouis/Recruitment-Selection-Process),
`rsp-dashboard/seeders/database.sql`) the DepEd process is compiled into
the schema. `applicants.status` is an 11-value ENUM from `PENDING` to
`ASSIGNED`/`COMPLETED`, and the scoring criteria are fixed columns such as
`scoreEducation`, `scorePbet` and `scorePpstCoi`. Supporting a different
process there means a migration plus code changes, and it stores the
person and the application together, so one person applying twice becomes
two rows.

OpenFlow replaces each of those with data:

| RSP (hard-coded) | OpenFlow phase 2 |
|---|---|
| `applicants.status` ENUM, 11 values | Stage keys in a pipeline definition (jsonb); the application stores `current_stage_key` and a version number; every move is an append-only `stage_transitions` row |
| One ENUM value order encodes the process | Explicit `transitions` per stage, checked at publish for reachability, and at move time (422 `transition_not_allowed`) |
| Fixed score columns | A form per stage (JSON Schema + UI schema) and `form_submissions.data` jsonb, so criteria are rows an admin can change (ADR 0007) |
| Rules in application code | Declarative gates evaluated by a pure interpreter, with human-readable failure reasons (ADR 0006) |
| Changing the process edits the live system | Published versions are immutable (trigger, every role), jobs pin a version, so in-flight applications keep their rules |
| Stage names double as reporting categories | Milestones: a fixed vocabulary mapped from custom stages (ADR 0008) |
| Person and application in one table | `candidates` and `applications` are separate |

The same engine runs both seed processes (DepEd teacher and a tech
software-engineer pipeline) with no code difference, which is the evidence
that the ENUM was a modelling choice and not a requirement. What I would
say if asked what was hard: keeping the engine pure (no I/O in gates and
validation) while still checking permission, scope, stage role, version and
gate in a defined order inside one locked transaction, and finding through
review that the order itself could leak data (ruling 14).
