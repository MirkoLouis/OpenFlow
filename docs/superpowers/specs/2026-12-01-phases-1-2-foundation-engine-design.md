# OpenFlow: Phases 1–2 (Foundation + Engine) Design

Date: 2026-12-01 · Source: `docs/blueprint.md` (copy of the "Configurable ATS — Blueprint" doc)

## Intent and why

OpenFlow is a configurable applicant tracking system (ATS). It is built as a
**hiring workflow engine**: the core entities (candidate, application,
transition, evaluation, audit) are fixed, and each organization's process is
stored as versioned data. It is a portfolio project for a posting that names
React/TS, FastAPI and PostgreSQL ("PostgreSQL mastery"). The project's story is
"turning RSP's hard-coded 11-value status ENUM and fixed score columns into a
pipeline engine". In RSP, the process was compiled into the schema; in OpenFlow
it becomes rows an admin edits.

This design covers the first two roadmap phases, each landing as its own PR:

1. **Foundation**: dev shell, Compose, migrations, auth, orgs, RLS, permission
   registry with a route-coverage test, preset roles.
2. **Engine with seeded pipelines**: pipeline versions, jobs, candidates,
   applications, transitions, gates, form submissions, two seed processes
   (DepEd Teacher I, Tech — Software Engineer), a minimal React board.

## Goals

- **Phase 1 exit:** an automated test proves that org A cannot read, insert or
  update org B's rows. It runs as the application DB role with a hand-written
  SQL query, with no help from the ORM or the app.
- **Phase 2 exit:** both seed processes run end to end on the same code. The API
  rejects invalid moves: disallowed transition, failed gate, missing permission
  or stage role, stale version. Both are proven by integration tests.
- Every API route declares a permission, or is explicitly marked public. A test
  fails the build otherwise.
- Every write goes to `audit_log` in the same transaction.

## Non-goals (later phases, per blueprint roadmap)

- Job queue, worker, executing on-enter actions, email (phase 3). Phase 2
  stores `on_enter` actions in definitions and validates them, but does not run
  them.
- Pipeline/form/rule builder UI, role editor UI, check panel, test run,
  publish/migrate flow (phase 4). Phase 2 has no UI or API for editing
  definitions; seeds are the only source.
- CSV import, dedup, search, reports (phase 5); candidate portal and file
  uploads (phase 6); setup wizard, backup/restore, NixOS module, GitHub Actions
  release (phase 7); LangGraph/AWS (phase 8).
- `field_definitions`, `files`, `message_templates`, `outbound_messages` and
  `jobs_queue` tables: not created in phases 1–2.

## Anti-goals (a failure even if it "works")

- Process logic in code (`if stage == "ranking"`). The engine knows only
  definitions and the four fixed system stages.
- Authorization that exists only in the UI or only in app code. The DB enforces
  org isolation (RLS), and the service layer enforces permissions.
- Executing user-supplied code. Gates are interpreted JSON only.
- Mutating a published pipeline version or form definition.
- Postgres from the distrobox/apt or `~/<db>-data`. Dev Postgres is project-local.

## Constraints

- Environment: Ubuntu distrobox on NixOS. Nix 2.34 works in the container, and
  Docker 29 is in the container (Podman on the host). nixpkgs `postgresql_18` is
  18.7.
- Conventions: user's `software-construction` / `software-delivery` skills and
  global CLAUDE.md (4-space indent, comment on every function/loop/conditional,
  layered architecture, centralized cross-cutting modules, branch + PR per phase).

## Approaches considered

The blueprint fixes the architecture: FastAPI + Postgres + React, DB-loaded FSM,
versioned JSON definitions. The open choices were decided as follows:

| Decision | Chosen | Rejected | Why |
|---|---|---|---|
| Auth | Cookie sessions: opaque token, hashed in Postgres | JWT access + refresh | Instant revocation; no refresh flow; fits a self-hosted browser app |
| DB access | SQLAlchemy 2.x **async** (psycopg 3 async driver) | Sync sessions | Idiomatic FastAPI; one mode for API and worker |
| Primary keys | **UUIDv7** (`uuidv7()` default, PG 18) | bigint identity | Non-enumerable public IDs; template export/import across installs doesn't collide |
| Gate language | **Custom JSON DSL** (blueprint shape) | JsonLogic | Expresses "all criteria of form X" and aggregates directly; maps 1:1 to the phase-4 sentence builder; easy to validate |
| Postgres | **18** | 19 | Mature; native `uuidv7()`; widest managed-host support |
| Type checker | **pyright** | mypy | Fast; good SQLAlchemy `Mapped[]` inference |
| Router | **React Router** | TanStack Router | Ubiquitous; few routes |
| Form rendering | **Small custom renderer** (React Hook Form + Tailwind) | react-jsonschema-form | Only 7 widget types; reused by the phase-4 form builder |

## Architecture

```
browser ──► FastAPI :8080 (prod: serves web/dist + /api) / Vite dev server ──/api──► FastAPI
                                                    │  routers → services → repositories
                                                    │  per-request txn: SET LOCAL app.org_id
                                                    ▼
                                          PostgreSQL 18 (RLS, FORCE)
                               roles: openflow_owner (DDL, migrations)
                                      openflow_app   (DML only, no BYPASSRLS)
```

### Repository layout

```
OpenFlow/
├── flake.nix / flake.lock      # devShell, packages, images, checks
├── process-compose.yaml        # dev: postgres (./.pgdata), api, web
├── deploy/compose.yaml + .env.example  # self-host test: postgres:18 + server image
├── CLAUDE.md, .gitattributes, .github/pull_request_template.md
├── server/                     # uv project, package "openflow", Python 3.14
│   ├── openflow/
│   │   ├── api/routers/        # HTTP only
│   │   ├── schemas/            # Pydantic request/response models
│   │   ├── services/           # business logic, authorization, transactions
│   │   ├── repositories/       # all queries
│   │   ├── models/             # SQLAlchemy tables
│   │   ├── engine/             # definition models, validator, gate interpreter, form validation
│   │   ├── seeds/              # pipeline + form JSON (deped_teacher_1, tech_software_engineer)
│   │   ├── core/               # config, db, logging, errors, security, permissions, audit
│   │   └── cli.py              # `openflow` CLI (create-org, seed-demo)
│   ├── alembic/
│   └── tests/
├── web/                        # Vite + React + TS strict + Tailwind
│   └── src/{features,components/ui,lib,routes}
└── docs/{blueprint.md,decisions/,superpowers/specs/}
```

## Phase 1: Foundation (PR 1)

### Dev environment

- `flake.nix` devShell has `python314`, uv (`UV_PYTHON_DOWNLOADS=never`), `nodejs_22`, `postgresql_18`,
  process-compose, ruff, pyright. The `shellHook` runs `initdb` into `./.pgdata`
  on first entry. It listens on a unix socket in `./.pgdata` and on
  `127.0.0.1:54329`, so it can't collide with anything else.
- `process-compose up` starts Postgres, runs migrations, then starts uvicorn
  `--reload` and `vite`.
- Bootstrap SQL creates databases `openflow` and `openflow_test` and the two
  roles. It is shared by the dev shell and the Compose Postgres init script.
- flake `packages`: `server` (uv2nix venv + `alembic/` + built `web/dist`) and
  `serverImage` (`dockerTools.buildLayeredImage`, one image). FastAPI serves
  `/api` and the SPA (static files + `index.html` fallback, path-resolved inside
  the dist dir) on :8080. Phase 3's worker reuses this image with another
  command. No Caddy and no Dockerfile; HTTPS is revisited in phase 7. (Your
  decision, per the `software-delivery` skill.)
- Deviation from the `software-delivery` skill, approved via the blueprint:
  Postgres comes from the devShell, not apt. apt has none here, and every clone
  gets the same 18.x.
- flake `checks`: ruff, pyright, eslint, `tsc --noEmit`, vitest, and pytest
  against a throwaway Postgres started inside the check.
- `deploy/compose.yaml` uses the Nix-built image (`nix build .#serverImage && docker load < result`)
  plus `postgres:18`. On start, the server container runs `alembic upgrade head`
  as the owner role, then uvicorn.

### Config

One `core/config.py` (pydantic-settings) reads env and fails fast:
`DATABASE_URL` (app role), `MIGRATION_DATABASE_URL` (owner role),
`SESSION_TTL_HOURS` (default 12), `COOKIE_SECURE` (default true), `LOG_LEVEL`,
`ALLOWED_ORIGINS`.

### Tenancy and RLS

- Every org-scoped table has `org_id uuid NOT NULL REFERENCES orgs`. RLS is
  `ENABLE` + `FORCE`, with one policy `USING (org_id = current_setting('app.org_id', true)::uuid) WITH CHECK (same)`.
  Unset context gives NULL, which matches no rows (fail closed).
- `openflow_owner` owns every table and runs migrations. `openflow_app` gets
  DML grants only, has no `BYPASSRLS`, and gets only `INSERT, SELECT` on
  append-only tables (`audit_log`, later `stage_transitions`).
- `core/db.py` provides a per-request `AsyncSession` dependency. It runs one
  transaction per request and executes `SELECT set_config('app.org_id', :org, true)`
  once the principal is known.
- **Login before org context.** Emails are globally unique (`citext`). Two
  `SECURITY DEFINER` functions, owned by the owner role with a fixed
  `search_path`, bypass RLS narrowly:
  - `auth_find_user(email)` returns id, org_id, password_hash and is_active.
  - `auth_resolve_session(token_hash)` returns user_id and org_id when the
    session is unexpired and the user is active.
  The app role may `EXECUTE` only these two functions.

### Phase 1 tables

| Table | Key columns / constraints |
|---|---|
| `orgs` | id, name, slug UNIQUE, created_at (RLS: `id = app.org_id`) |
| `users` | id, org_id, email citext UNIQUE, display_name, password_hash (argon2id), is_active, created_at |
| `roles` | id, org_id, key (slug, UNIQUE per org), name, preset_key NULL, is_locked bool |
| `role_grants` | role_id, org_id, permission_key text, scope CHECK IN ('all','assigned','own'); PK(role_id, permission_key) |
| `user_roles` | user_id, role_id, org_id; PK(user_id, role_id) |
| `sessions` | id, org_id, user_id, token_hash bytea UNIQUE, created_at, expires_at, last_seen_at |
| `audit_log` | id, org_id, actor_id NULL, action, entity_type, entity_id, data jsonb, at timestamptz |

All FKs are indexed. Permission keys are not FKs: the registry lives in code,
and a test asserts that every stored key exists in the registry.

### Auth

- `POST /api/auth/login` verifies the password with argon2-cffi and creates a
  32-byte random token. Postgres stores only its SHA-256 hash. The response
  sets the `openflow_session` cookie: HttpOnly, SameSite=Lax, Secure per config,
  Path=/.
- `POST /api/auth/logout` deletes the session row. `GET /api/auth/me` returns
  the user, roles and effective permissions with scopes, for the UI.
- CSRF: SameSite=Lax, plus a check that every non-GET request's `Origin`
  matches `ALLOWED_ORIGINS`.
- Login is rate-limited in-process, per email and per IP. This is not
  distributed, which is acceptable for single-server self-hosting (my call).

### Permission registry and enforcement

- `core/permissions.py` holds the full catalog from the blueprint, including
  `template.manage`. Each entry has key, area, label, description and
  `depends_on` (e.g. `application.move` → `application.view`). The registry is
  the authority, and the future role editor UI is generated from it.
- `require("application.move")` is a FastAPI dependency. It loads the
  principal's grants, raises 403 if the permission is missing, and otherwise
  returns a `Principal` carrying the scope. Services use the scope to filter
  queries:
  - `all`: the whole org.
  - `assigned`: jobs where the user is in `job_team` (phase 2).
  - `own`: rows with `created_by = user`.
- `public_route()` marks login, logout and health explicitly.
- **Route-coverage test:** walks `app.routes` and fails if any route has
  neither marker.
- **Preset roles:** `create_org` seeds six presets with the grants from the
  blueprint table: Owner (locked, all), HR Admin, Recruiter, Hiring manager,
  Evaluator/Interviewer, Viewer/Auditor.
- **Invariants enforced in services, with tests:** at least one active Owner at
  all times, and a user can't remove `role.manage` from their own last role.
  These matter now only through the CLI; the role editor comes in phase 4.

### Cross-cutting modules

- `core/errors.py`: one exception hierarchy plus handlers. The response shape is
  `{"error": {"code", "message", "details"}}`.
- `core/logging.py`: structlog JSON logs with a request ID (`X-Request-ID`
  in/out).
- `core/audit.py`: `record(session, actor, action, entity, data)`, called by
  services inside their transaction.
- `GET /api/health` checks the DB connection.

### CLI

- `openflow create-org --name --slug --owner-email`: prompts for the password,
  seeds preset roles and (from phase 2) the seed pipelines.
- `openflow seed-demo`: creates demo orgs A and B with users for each preset,
  jobs, candidates and applications. Built out fully in phase 2.

### Frontend (phase 1)

- Vite + React + TS strict + Tailwind, React Router, TanStack Query.
- `lib/apiClient.ts` uses `credentials: 'include'` and normalizes the error
  shape.
- Login page, plus an authenticated shell showing the current user, org and
  roles. Other routes redirect to login on 401.

### Phase 1 verification

- `pytest`, run as `openflow_app` against `openflow_test`:
  - **RLS isolation:** with `app.org_id = A`, raw `SELECT * FROM users` returns
    only A's rows. `INSERT` with org B's id fails the `WITH CHECK`. `UPDATE`
    of B's row affects 0 rows. With no context set, 0 rows are returned. This
    runs for every org-scoped table, which the test discovers from
    `pg_policies` / `information_schema` so that new tables can't be skipped.
  - The route-coverage test, auth flow tests (login, bad password, inactive
    user, expired session, logout) and preset role grant tests.
- `nix flake check` passes.
- `docker compose up` brings up a stack where login works in the browser
  (screenshot).

## Phase 2: Engine with seeded pipelines (PR 2)

### Pipeline definition (stored in `pipeline_versions.definition`)

Pydantic models in `engine/definition.py` are the schema. Shape:

```json
{
  "schema_version": 1,
  "stages": [
    {
      "key": "initial_eval",
      "name": "Initial Evaluation",
      "milestone": "screening",
      "form_key": "deped_qs_eval",
      "gate": {"all": [{"form": "deped_qs_eval", "field": "criteria.*.status", "eq": "QUALIFIED"}]},
      "transitions": ["assessment", "waitlist"],
      "allowed_roles": ["hr_admin", "evaluator"],
      "on_enter": [{"type": "send_email", "template": "notice_of_qualification"}],
      "applicant_text": {"en": "Your documents are being evaluated."}
    }
  ]
}
```

- **System stages:** `applied` (start), `hired`, `not_selected` and `withdrawn`
  (terminal) are implicit and fixed. Every non-terminal stage can always reach
  `not_selected` and `withdrawn`. `applied` lists its own `transitions`.
- **Milestones** (fixed enum in code, my call): `applied`, `screening`,
  `assessment`, `interview`, `decision`, `offer`, `hired`, `not_selected`,
  `withdrawn`.
- **`on_enter` types are validated** (`send_email`, `generate_document`,
  `notify_role`, `remind_after_days`) but not executed until phase 3.
- **The publish validator** (`engine/validate.py`) runs on seed load. It
  reports all problems at once, in plain words:
  - stage keys are unique and don't clash with system keys;
  - every transition target exists;
  - every stage is reachable from `applied`, and `hired` is reachable;
  - every milestone is valid;
  - every `form_key` exists in the same version's form set;
  - a gate references only forms of the same or earlier stages, in list order;
  - `allowed_roles` keys exist in the org.

### Gate DSL (`engine/gates.py`)

```
cond := {"all": [cond...]} | {"any": [cond...]} | {"not": cond} | leaf | agg
leaf := {"form": key, "field": path, <op>: value}        op ∈ eq ne gt gte lt lte in
agg  := {"agg": "avg"|"min"|"max"|"count", "form": key, "field": path, <op>: value}
path := dot-separated segments; "*" matches every key/item at that level
```

- A leaf evaluates over **all submissions** of that form for the application.
  It is true iff at least one value matched and every matched value satisfies
  the op. With multiple evaluators, everyone must agree.
- An `agg` evaluates the numeric values across all submissions and matches,
  e.g. a panel average ≥ 3.5. `count` counts submissions.
- **No submissions means false.**
- The interpreter returns `GateResult(passed, failures: [human-readable reason])`.
  It is pure: no I/O and no `eval`. It is unit-tested exhaustively.

### Forms

- Each form is a JSON Schema (draft 2020-12) plus a `ui_schema`, which maps
  field → widget, label and order. Widgets: `text`, `number`, `date`, `select`,
  `score_1_5`, `pass_fail_reason` (`{status: QUALIFIED|DISQUALIFIED, reason}`,
  where the reason is required when disqualified) and `checklist`.
- `file` is deferred to phase 6.
- The backend validates submissions with `jsonschema` (Draft202012Validator).
  The frontend renders the same document with a custom React Hook Form renderer.

### Phase 2 tables

| Table | Key columns / constraints |
|---|---|
| `pipeline_templates` | id, org_id, kind CHECK IN ('pipeline','stage','field_set'), name, is_builtin, source_template_version_id NULL. Phase 2 uses only `pipeline` |
| `pipeline_versions` | id, org_id, template_id, version int, definition jsonb, published_at, published_by; UNIQUE(template_id, version); immutable (no UPDATE/DELETE grant + trigger raising on UPDATE) |
| `form_definitions` | id, org_id, pipeline_version_id, key, json_schema jsonb, ui_schema jsonb; UNIQUE(pipeline_version_id, key); immutable. Forms are versioned with the pipeline version they belong to (my call; simplest way to satisfy "validated against its schema version") |
| `jobs` | id, org_id, title, department, location, headcount int CHECK > 0, status CHECK IN ('draft','open','closed'), pipeline_version_id, opens_at, closes_at, custom jsonb, created_by |
| `job_team` | job_id, user_id, org_id; PK(job_id, user_id); drives `assigned` scope |
| `candidates` | id, org_id, full_name, email citext, phone, custom jsonb, created_by; partial unique index on (org_id, lower(email)) where email not null |
| `applications` | id, org_id, job_id, candidate_id, pipeline_version_id, current_stage_key, version int (optimistic concurrency), created_by, created_at, updated_at; UNIQUE(job_id, candidate_id) |
| `stage_transitions` | id, org_id, application_id, from_stage NULL, to_stage, actor_id, reason, gate_overridden bool, at; append-only (INSERT/SELECT only) |
| `form_submissions` | id, org_id, application_id, stage_key, form_definition_id, evaluator_id, data jsonb, submitted_at, updated_at; UNIQUE(application_id, stage_key, evaluator_id) |

Creating an application writes its first transition (`NULL → applied`). Reports
then derive everything from history.

### Move service (`services/moves.py`)

`move(principal, application_id, to_stage, expected_version, reason, override_gate=False)`
runs in one transaction:

1. `SELECT … FOR UPDATE` the application, scoped to the org through RLS.
2. If `version != expected_version`, return **409**.
3. Load the definition. Return **422 `transition_not_allowed`** unless
   `to_stage` is in the current stage's transitions, or is one of the
   always-allowed terminals.
4. **Permission (403):**
   - `application.move`, or `application.reject` for `not_selected`, or
     `application.withdraw_on_behalf` for `withdrawn`;
   - scope-checked against the application;
   - **and** the principal has a role listed in the current stage's
     `allowed_roles` (an empty list means any role with the permission).
5. **Gate:** a stage's gate is its *exit* condition ("Moving on"). It is
   evaluated for **forward** moves only: the target comes later in stage-list
   order, or is `hired`. Backward moves, moves to a non-terminal stage earlier
   in the list, and moves to `not_selected`/`withdrawn` skip the gate. A failed
   gate returns **422 `gate_failed`** with the reasons. With `override_gate`,
   the principal needs `application.override_gate` and a non-empty reason, and
   `gate_overridden=true` is recorded.
6. Insert the transition, update `current_stage_key` and `version + 1`, and
   write to the audit log.

### Submissions

- `POST /applications/{id}/submissions` requires `evaluation.submit` and an
  allowed stage role, and is only valid for the current stage's form. It
  upserts the evaluator's own row and validates against `jsonschema`, returning
  422 with field paths.
- After submit, editing needs `evaluation.edit_after_submit`.
- **Reading other evaluators' submissions** requires `evaluation.view_others`,
  so interviewers don't anchor on colleagues' scores. Your own submission is
  visible with `evaluation.view_own`.

### API (phase 2)

All routes are under `/api`, and each one declares a permission.

- `GET /jobs`, `POST /jobs` (from a published pipeline version), `GET /jobs/{id}`
- `GET /jobs/{id}/board`: stages in definition order plus system stages, with
  applications per stage (scope-filtered)
- `POST /candidates`, `GET /candidates/{id}`. `candidate.view_sensitive`
  controls email and phone in responses.
- `POST /applications`, `GET /applications/{id}`, including history and the
  currently allowed moves computed for this principal (a UI hint only)
- `POST /applications/{id}/moves`
- `GET/POST /applications/{id}/submissions`
- `GET /pipeline-versions/{id}`: definition plus forms

### Seeds

`server/openflow/seeds/` holds the two processes (inside the package so the wheel and image ship them). They are loaded into every new org as
built-in templates with version 1, run through the same validator.

- **DepEd Teacher I:** stages run initial evaluation against the qualification
  standards (education, training, experience, eligibility, each
  `pass_fail_reason`), then assessment, ranking and appointment. The
  initial-evaluation gate requires all criteria QUALIFIED. The assessment form
  has numeric scores, and ranking is gated on assessment completion.
- **Tech — Software Engineer:** stages run application review, recruiter
  screen, technical screen, interview loop, debrief and offer. Each step has a
  `score_1_5` scorecard per interviewer. The interview loop gate is an average
  ≥ 3.5 with count ≥ 2, and the offer is gated on the debrief decision.

`seed-demo` creates orgs A and B with a user per preset role, jobs on both
pipelines, and candidates at various stages.

### Frontend (phase 2)

- Jobs list.
- Job board: a column per stage, cards per application, with candidate name
  and days in stage.
- Clicking a card opens a side panel with:
  - candidate info (sensitive fields only if returned);
  - the current-stage form (custom renderer), with your own submission
    editable;
  - others' submissions, if permitted;
  - stage history;
  - move buttons for the allowed moves, with a reason prompt for reject and
    override;
  - API errors (gate failure reasons, 409 "someone else moved this — reload")
    rendered inline.
- Moves use buttons. There is no drag-and-drop on the board in phase 2 (my
  call; DnD arrives with the phase-4 builder).

### Phase 2 verification

- Unit tests for the gate interpreter (all ops, wildcard, aggregates, no-data)
  and for the validator (each rule, with a failing fixture). The two seeds
  must pass validation.
- **End-to-end API tests** drive one DepEd applicant to `hired` and one Tech
  applicant to `hired`, plus a rejection path each, on the same code.
- **Negative tests:**
  - a disallowed transition returns 422;
  - a failed gate returns 422 with reasons;
  - missing permission, out-of-scope job, or role not in `allowed_roles`
    returns 403;
  - a stale `expected_version` returns 409;
  - override without permission or without a reason is rejected;
  - an evaluator can't see others' scores without `view_others`;
  - org A can't see or move org B's application (404).
- **Concurrency test:** two concurrent moves on one application leave exactly
  one transition and give the other request a 409.
- Vitest covers the form renderer (each widget, required and conditional
  reason).
- **Manual check:** `seed-demo`, then log in as Recruiter and as Evaluator and
  move applicants through both boards (screenshots).

## Resolved details (from the builder check; all my calls unless noted)

**Scopes.** A grant has exactly one scope per (role, permission). Meaning by
resource:

| Resource | `all` | `assigned` | `own` |
|---|---|---|---|
| jobs | org | user is on `job_team` | `created_by = user` |
| candidates and applications | org | the job's `job_team` contains the user | `created_by = user` |
| submissions | org | the job's `job_team` contains the user | `evaluator_id = user` |

Evaluator preset grants:
- `application.view`: assigned;
- `evaluation.submit`: assigned;
- `evaluation.view_own`: own;
- no `view_others`, no `candidate.view_sensitive`.

`seed-demo` puts evaluators and hiring managers on specific jobs' `job_team`, so
both the positive and negative paths are exercised.

**Preset role keys:** `owner`, `hr_admin`, `recruiter`, `hiring_manager`,
`evaluator`, `viewer`. `create_org` seeds presets first, then loads the seed
pipelines, which may reference only these keys.

**Stage roles:**
- An empty or missing `allowed_roles` (including `applied`) means any role
  holding the permission.
- The stage-role check applies to move, reject and submit on the current stage.
- `withdraw_on_behalf` is not stage-restricted.

**Waitlist** is an ordinary stage in a seed: milestone `decision`, placed after
ranking or debrief. It can transition back to the stage before it or to
`hired`.

**Gate paths:**
- Paths are rooted at the submission's `data` object.
- `*` matches every key of an object or every item of an array. So
  `criteria.*.status` reads each criterion's `pass_fail_reason.status`.
- The validator rule is: a gate may reference the stage's own form and the
  forms of earlier stages.

**Privileges:**
- Migrations, `create-org` and `seed-demo` run as `openflow_owner`, via
  `MIGRATION_DATABASE_URL`, because only the owner can create orgs.
- RLS is FORCEd, so the CLI generates the org id, calls
  `set_config('app.org_id', …, true)`, and then inserts. The `orgs` policy
  checks `id = app.org_id`.
- The immutability trigger blocks UPDATE/DELETE for every role, owner
  included. Seeds are only ever INSERTed.
- Per-org copies of seeds are intended: a seed change never alters an existing
  org's versions, which is the frozen-version rule.

**Login:** `auth_find_user` returns `org_id`. The service sets `app.org_id`
before inserting the session row. Emails are globally unique, so demo orgs
use distinct emails.

**Creation rules:**
- `POST /candidates` requires `candidate.create`. A duplicate email in the org
  returns 409 with the existing candidate's id.
- `POST /applications` requires `candidate.create` plus the job in
  `application.view` scope. It is allowed only on `open` jobs, and a duplicate
  returns 409.
- Job routes:
  - `POST /jobs` requires `job.create`;
  - `PATCH /jobs/{id}` (status) requires `job.edit` / `job.close_reopen`;
  - `PUT /jobs/{id}/team` requires `job.manage_team`.

**CSRF:** a non-GET request carrying the session cookie must send an `Origin`
header in `ALLOWED_ORIGINS`. A missing `Origin` is rejected, and tests send
it.

**Images (needs your OK at the time):** uv2nix plus `dockerTools` is the plan.
If uv2nix blocks progress, I stop and ask before falling back to a Dockerfile.

## Delivery

- `git init` with `main`. Phase 1 lands on `feat/phase-1-foundation` and phase
  2 on `feat/phase-2-engine`, each as one PR with the description format from
  CLAUDE.md. Creating the GitHub remote, and every push, is the user's call.
- Each phase ends with a short retro note in `docs/decisions/`, alongside ADRs
  for the decisions above.

## Left to the builder

- Exact uv2nix wiring and the process-compose layout.
- SQLAlchemy model/repository internals and Alembic migration split (one
  migration per logical change).
- Tailwind styling and component structure within the conventions.
- Exact preset grant lists per role, derived from the blueprint's preset table.
- Exact field lists in the seed forms, guided by DepEd QS criteria and common
  tech scorecards.
