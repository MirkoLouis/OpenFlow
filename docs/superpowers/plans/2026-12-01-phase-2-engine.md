# OpenFlow Phase 2 (Engine with Seeded Pipelines) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the hiring workflow engine:
- versioned pipeline definitions, with a publish validator;
- a JSON gate interpreter;
- JSON-Schema forms;
- jobs, candidates, applications, transitions and submissions;
- two seed processes (DepEd Teacher I, Tech — Software Engineer) running end
  to end on the same code;
- a minimal React board.

**Architecture:** pure engine modules (`openflow/engine/`) hold definition
models, the validator, the gate interpreter and form validation. They have no
I/O, so they are unit-tested in isolation.
- Services load the application's pinned `pipeline_versions.definition` and
  enforce the four move checks inside one `FOR UPDATE` transaction: transition
  allowed, gate, permission + scope + stage role, and version.
- All new tables follow the phase 1 RLS and grant pattern.

**Tech Stack:** as in Phase 1, plus `jsonschema` (Draft 2020-12) on the
backend. The frontend reuses React Hook Form for the custom renderer.

**Spec:** `docs/superpowers/specs/2026-12-01-phases-1-2-foundation-engine-design.md` (sections "Phase 2", "Resolved details"). Prerequisite: the Phase 1 plan is merged.

## Global Constraints

- All Phase 1 global constraints apply.
- Branch `feat/phase-2-engine`, created from `main` after the Phase 1 merge.
- System stage keys `applied` (start), `hired`, `not_selected`, `withdrawn` (terminals) are reserved; seeds/definitions may not define them.
- Milestones (fixed, in code): `applied, screening, assessment, interview, decision, offer, hired, not_selected, withdrawn`.
- `on_enter` action types are validated but never executed in this phase: `send_email{template}`, `generate_document{template}`, `notify_role{role}`, `remind_after_days{days:int>0}`.
- Form widgets: `text, number, date, select, score_1_5, pass_fail_reason, checklist` (no `file`).
- `pass_fail_reason` value: `{"status": "QUALIFIED"|"DISQUALIFIED", "reason": str}`; `reason` required (non-empty) when `DISQUALIFIED`.
- Move error codes:
  - 409 `version_conflict`;
  - 422 `transition_not_allowed`;
  - 422 `gate_failed` (`details.reasons: list[str]`);
  - 403 `missing_permission` / `out_of_scope` / `stage_role_not_allowed`;
  - 422 `override_reason_required`.
  - Not-found and other orgs: 404 `not_found`.
- Published versions and form definitions are immutable: no UPDATE/DELETE grant + trigger raising `immutable_row` for every role.
- Scope semantics: the table in the spec's "Resolved details". The widest scope across roles wins.

## Review Focus

- **Two evaluators submit at the same stage and only one passes:** a leaf gate
  fails (everyone must agree), while an `avg` gate uses both. Pinned in Task 2
  (`test_leaf_requires_all_submissions`, `test_avg_over_submissions`).
- **The user double-clicks "Move", or two staff move the same applicant:**
  exactly one transition, and the other gets 409. Pinned in Task 7
  (`test_concurrent_moves_one_wins`).
- **Submitting a form for a stage that isn't current, or after the
  application left that stage:** 422 `stage_not_current`. Pinned in Task 8
  (`test_submit_for_non_current_stage_rejected`).
- **A gate referencing a form that has no submissions yet:** the gate fails
  with a readable reason ("No submissions for form 'X'"), not a 500. Pinned in
  Task 2 (`test_no_submissions_is_false_with_reason`).
- **An evaluator opening the board for a job they aren't assigned to:** 403
  `out_of_scope` or an empty list, never other jobs' candidates. Pinned in
  Task 9 (`test_evaluator_board_only_assigned_jobs`).

---

## File map

```
server/openflow/engine/{__init__,definition,validate,gates,forms,paths}.py
server/openflow/engine/seeds.py                         # load + validate seed JSON
server/openflow/seeds/{deped_teacher_1,tech_software_engineer}/{pipeline.json,forms/*.json}
server/alembic/versions/0002_engine.py
server/openflow/models/{pipeline,job,candidate,application,submission}.py
server/openflow/repositories/{pipelines,jobs,candidates,applications,transitions,submissions}.py
server/openflow/services/{scope,pipelines,jobs,candidates,applications,moves,submissions,board}.py
server/openflow/schemas/{jobs,candidates,applications,submissions,pipelines,board}.py
server/openflow/api/routers/{jobs,candidates,applications,pipelines}.py
server/tests/engine/test_{definition,validate,gates,forms,seeds}.py
server/tests/test_{engine_rls,jobs,candidates,moves,submissions,board,e2e_pipelines}.py
web/src/features/{jobs,board,application,forms}/…
```

---

### Task 1: Definition models and publish validator

**Files:**
- Create: `server/openflow/engine/{definition,validate,paths}.py`, `server/tests/engine/test_definition.py`, `server/tests/engine/test_validate.py`

**Interfaces:**
- Produces:
  - `SYSTEM_STAGES = ("applied", "hired", "not_selected", "withdrawn")`.
  - `TERMINALS = frozenset({"hired", "not_selected", "withdrawn"})`.
  - `Milestone = Literal[...]`.
  - Pydantic models with `extra="forbid"`:
    - `OnEnterAction`: a discriminated union on `type`.
    - `StageDefinition(key: str (pattern ^[a-z][a-z0-9_]{1,40}$), name: str, milestone: Milestone, form_key: str | None, gate: GateCondition | None, transitions: list[str], allowed_roles: list[str] = [], on_enter: list[OnEnterAction] = [], applicant_text: dict[str, str] = {})`.
    - `PipelineDefinition(schema_version: Literal[1], applied_transitions: list[str], stages: list[StageDefinition])`.
    - `GateCondition` is a Pydantic tagged union of `AllCondition | AnyCondition | NotCondition | LeafCondition | AggregateCondition`. Leaf and aggregate have exactly one op among `eq ne gt gte lt lte in`; this is checked by a model validator.
  - `paths.parse_path(path: str) -> tuple[str, ...]`, which rejects empty
    segments.
  - `validate.validate_definition(definition: PipelineDefinition, form_keys: set[str], role_keys: set[str]) -> list[str]`.
    It returns all problems in plain words, and an empty list means valid.
    Rules from the spec:
    - stage keys are unique and not system keys;
    - every transition target exists or is a terminal;
    - every stage is reachable from `applied`;
    - `hired` is reachable;
    - `form_key` is in `form_keys`;
    - gate forms belong to the same or earlier stages;
    - `allowed_roles` keys are in `role_keys`.
  - `validate.forward_targets(definition, from_stage: str) -> set[str]`:
    targets later in list order, plus `hired`. The move service uses it for
    the gate rule.
  - `validate.allowed_targets(definition, from_stage) -> set[str]`: the
    declared transitions, plus `not_selected`/`withdrawn` from any
    non-terminal. Terminals have none.

- [ ] **Step 1: Write failing tests.** One test per rule, with a minimal
  failing fixture asserting the message text. Examples:

```python
def test_rejects_system_key():
    problems = validate_definition(definition_with(stage("hired")), set(), set())
    assert "Stage key 'hired' is reserved" in problems

def test_unreachable_stage():
    assert "Stage 'ranking' can't be reached from Applied" in problems

def test_gate_references_later_form():
    assert "Gate on 'screen' uses form 'panel_form' from a later stage 'panel'" in problems

def test_hired_unreachable(): ...
def test_unknown_role(): assert "Stage 'screen' allows unknown role 'school_head'" in problems
def test_valid_minimal_pipeline_has_no_problems(): assert validate_definition(...) == []
def test_allowed_targets_always_include_exits(): assert {"not_selected", "withdrawn"} <= allowed_targets(d, "screen")
def test_terminal_has_no_targets(): assert allowed_targets(d, "hired") == set()
def test_forward_targets_by_list_order(): ...
def test_leaf_needs_exactly_one_op(): with pytest.raises(ValidationError): LeafCondition(form="f", field="a", eq=1, gt=2)
```

- [ ] **Step 2: Run them and confirm they fail.** `uv run pytest tests/engine -v`.
  Expected: FAIL.
- [ ] **Step 3: Implement.** Reachability is a BFS over `allowed_targets`,
  starting from `applied` (which uses `applied_transitions`).
- [ ] **Step 4: Run the tests and confirm they pass.** Expected: PASS.
- [ ] **Step 5: Commit:** `feat(engine): add pipeline definition models and publish validator`.

### Task 2: Gate interpreter

**Files:**
- Create: `server/openflow/engine/gates.py`, `server/tests/engine/test_gates.py`

**Interfaces:**
- Consumes: `GateCondition` and `parse_path` (Task 1).
- Produces:
  - `@dataclass(frozen=True) GateResult(passed: bool, failures: tuple[str, ...])`.
  - `evaluate_gate(condition: GateCondition | None, submissions: Mapping[str, Sequence[Mapping[str, Any]]]) -> GateResult`.
    - `submissions` maps form_key to the list of submission `data` dicts.
    - A `None` condition passes.
    - The function is pure: no I/O, no `eval`.
  - Semantics (spec "Gate DSL" and "Resolved details"):
    - Paths are rooted at `data`, and `*` expands over object values or array
      items.
    - A leaf is true iff at least one value matched across all submissions of
      the form and every value satisfies the op.
    - An `agg` computes over the numeric matched values across submissions
      (`count` counts submissions).
    - `all`, `any` and `not` compose.
    - A missing form or no matches is false.
    - Failure messages are plain English and name the form, field, expected
      and actual values, e.g.
      `"deped_qs_eval: criteria.experience.status is DISQUALIFIED, needs QUALIFIED"`
      and `"panel_interview: average of score is 3.0, needs ≥ 3.5"`.
    - Comparing values of different types (str vs number) is false with a
      message, never an exception.

- [ ] **Step 1: Write failing tests.**

```python
def test_none_gate_passes(): assert evaluate_gate(None, {}).passed
def test_wildcard_all_qualified():
    data = {"criteria": {"education": {"status": "QUALIFIED"}, "experience": {"status": "QUALIFIED"}}}
    assert evaluate_gate(leaf("qs", "criteria.*.status", eq="QUALIFIED"), {"qs": [data]}).passed
def test_wildcard_one_disqualified_fails_with_reason():
    result = evaluate_gate(...)
    assert not result.passed and "criteria.experience.status is DISQUALIFIED" in result.failures[0]
def test_leaf_requires_all_submissions(): ...            # two submissions, one fails → False
def test_avg_over_submissions():
    cond = agg("avg", "panel", "score", gte=3.5)
    assert evaluate_gate(cond, {"panel": [{"score": 4}, {"score": 3}]}).passed       # 3.5
    assert not evaluate_gate(cond, {"panel": [{"score": 3}, {"score": 3}]}).passed
def test_count_submissions(): ...                         # count gte 2
def test_no_submissions_is_false_with_reason():
    result = evaluate_gate(leaf("qs", "x", eq=1), {})
    assert not result.passed and result.failures == ("No submissions for form 'qs'",)
def test_any_not_compose(): ...
def test_in_operator(): ...
def test_type_mismatch_is_false_not_error(): ...
def test_array_wildcard(): ...                             # checklist items
```

- [ ] **Step 2: Run them and confirm they fail.** `uv run pytest tests/engine/test_gates.py -v`.
  Expected: FAIL.
- [ ] **Step 3: Implement** `evaluate_gate` as a recursive match on the
  condition type. Write a helper
  `extract_values(data, path) -> list[Any]` for wildcard expansion.
- [ ] **Step 4: Run the tests and confirm they pass.** Expected: PASS.
- [ ] **Step 5: Commit:** `feat(engine): add declarative gate interpreter`.

### Task 3: Form definitions and submission validation

**Files:**
- Create: `server/openflow/engine/forms.py`, `server/tests/engine/test_forms.py`

**Interfaces:**
- Produces:
  - `Widget = Literal["text","number","date","select","score_1_5","pass_fail_reason","checklist"]`.
  - `UiField(widget: Widget, label: str, order: int, help: str | None = None)`.
  - `FormDefinitionDoc(key: str, title: str, json_schema: dict, ui_schema: dict[str, UiField])`.
    `ui_schema` keys are top-level property names, or dotted paths for nested
    groups like `criteria.education`.
  - `check_form_definition(doc: FormDefinitionDoc) -> list[str]`:
    - the schema is valid Draft 2020-12 (`Draft202012Validator.check_schema`);
    - every ui field maps to a schema property;
    - `pass_fail_reason` properties use the shared `$defs/pass_fail_reason`
      subschema, provided by `PASS_FAIL_REASON_SCHEMA`, which enforces the
      reason via `if/then`;
    - `score_1_5` is an integer with minimum 1 and maximum 5.
  - `validate_submission(doc: FormDefinitionDoc, data: dict) -> list[FieldError]`,
    where `FieldError(path: str, message: str)` and the path is dotted, from
    `error.absolute_path`.

- [ ] **Step 1: Write failing tests.**

```python
def test_disqualified_requires_reason():
    errors = validate_submission(qs_form, {"criteria": {"education": {"status": "DISQUALIFIED", "reason": ""}, ...}})
    assert FieldError("criteria.education.reason", ANY) in errors
def test_score_out_of_range(): ...      # 6 → error at "score"
def test_valid_submission_no_errors(): ...
def test_ui_field_without_schema_property(): assert "UI field 'foo' has no schema property" in check_form_definition(bad)
def test_invalid_json_schema_reported(): ...
```

- [ ] **Step 2: Run them and confirm they fail, then implement, then run them
  again and confirm they pass.** `uv run pytest tests/engine/test_forms.py -v`.
- [ ] **Step 3: Commit:** `feat(engine): add json-schema form definitions and submission validation`.

### Task 4: Seed pipelines

Note: seeds live under `server/openflow/seeds/` (not `server/seeds/`) so the wheel and image package them.

**Files:**
- Create: `server/openflow/seeds/deped_teacher_1/pipeline.json`, `server/openflow/seeds/deped_teacher_1/forms/{deped_qs_eval,deped_assessment,deped_ranking}.json`, `server/openflow/seeds/tech_software_engineer/pipeline.json`, `server/openflow/seeds/tech_software_engineer/forms/{app_review,recruiter_screen,tech_screen,interview_scorecard,debrief}.json`, `server/openflow/engine/seeds.py`, `server/tests/engine/test_seeds.py`

**Interfaces:**
- Consumes: Tasks 1–3, and `PRESET_ROLES` keys (Phase 1).
- Produces:
  - `SeedPipeline(slug: str, name: str, definition: PipelineDefinition, forms: dict[str, FormDefinitionDoc])`.
  - `load_seed_pipelines(seeds_dir: Path = default) -> list[SeedPipeline]`:
    the directory is resolved inside the package. It raises `SeedError` with
    all problems if either the validator or `check_form_definition` reports
    any.
- **DepEd Teacher I** (`slug` `deped_teacher_1`):
  - `applied_transitions = ["initial_eval"]`.
  - **`initial_eval`** (milestone screening, form `deped_qs_eval`):
    - the form has `criteria.{education,training,experience,eligibility}`,
      each a `pass_fail_reason`;
    - gate: all `criteria.*.status eq QUALIFIED`;
    - transitions `["assessment"]`;
    - roles `hr_admin`, `evaluator`;
    - on_enter `send_email{template:"acknowledgement"}`.
  - **`assessment`** (assessment, form `deped_assessment`):
    - the form has integer scores `education`, `training`, `experience`,
      `performance`, `demo_teaching`, `interview` and `potential`, plus
      `remarks`;
    - gate: `count gte 1`;
    - transitions `["ranking"]`.
  - **`ranking`** (decision, form `deped_ranking`: `rank` integer,
    `remarks`):
    - transitions `["appointment", "waitlist"]`.
  - **`waitlist`** (decision, no form): transitions `["ranking", "appointment"]`.
  - **`appointment`** (offer, no form): transitions `["hired"]`;
    on_enter `generate_document{template:"appointment_paper"}`.
- **Tech — Software Engineer** (`slug` `tech_software_engineer`):
  - `applied_transitions = ["app_review"]`.
  - **`app_review`** (screening; form `app_review`: `pass_fail_reason` field
    `decision`): gate `decision.status eq QUALIFIED`.
  - **`recruiter_screen`** (screening; form `recruiter_screen`:
    `score_1_5` `communication`, `motivation`, plus `notes`): gate
    `avg communication gte 3`.
  - **`tech_screen`** (assessment; form `tech_screen`: `score_1_5`
    `problem_solving`, `code_quality`, plus `notes`): gate
    `avg problem_solving gte 3`.
  - **`interview_loop`** (interview; form `interview_scorecard`: `score_1_5`
    `score`, checklist `signals`, plus `notes`):
    - gate `all [count gte 2, avg score gte 3.5]`;
    - roles `hiring_manager`, `evaluator`;
    - on_enter `notify_role{role:"evaluator"}`.
  - **`debrief`** (decision; form `debrief`: select `recommendation` in
    `hire`/`no_hire`): gate `recommendation eq "hire"`; transitions `["offer"]`.
  - **`offer`** (offer, no form): transitions `["hired"]`.
  - Every stage's `transitions` lists the next stage, except where noted
    above.

- [ ] **Step 1: Write failing tests.**

```python
def test_both_seeds_load_and_validate():
    seeds = load_seed_pipelines()
    assert {seed.slug for seed in seeds} == {"deped_teacher_1", "tech_software_engineer"}
def test_seed_roles_are_preset_keys(): ...   # all allowed_roles ⊆ PRESET_ROLES
def test_deped_gate_blocks_one_disqualified_criterion(): ...   # evaluate_gate with a realistic submission
def test_tech_interview_gate_needs_two_interviewers(): ...
def test_broken_seed_reports_all_problems(tmp_path): ...       # copy + break two things → SeedError lists both
```

- [ ] **Step 2: Run them and confirm they fail, then write the JSON and
  `seeds.py`, then run them again and confirm they pass.**
  `uv run pytest tests/engine/test_seeds.py -v`.
- [ ] **Step 3: Commit:** `feat(engine): add deped teacher i and tech software engineer seed pipelines`.

### Task 5: Engine schema migration, immutability, seed install per org

**Files:**
- Create: `server/alembic/versions/0002_engine.py`, `server/openflow/models/{pipeline,job,candidate,application,submission}.py`, `server/openflow/repositories/pipelines.py`, `server/openflow/services/pipelines.py`, `server/tests/test_engine_rls.py`
- Modify: `server/openflow/services/orgs.py` (`create_org` installs the seeds
  after the presets), `server/tests/test_rls.py` (add the new tables to
  `ORG_SCOPED_TABLES`; the existence test already guards this)

**Interfaces:**
- Consumes: `rls_sql` (Phase 1), `load_seed_pipelines` (Task 4).
- Produces:
  - Tables from the spec's "Phase 2 tables", with constraints, FK indexes and
    RLS:
    - a GIN index on `form_submissions.data`;
    - an index on `applications(job_id, current_stage_key)`;
    - an index on `stage_transitions(application_id, at)`.
  - Grants to the app role:
    - `stage_transitions`: SELECT and INSERT only;
    - `pipeline_versions` and `form_definitions`: SELECT and INSERT only;
    - the trigger function `forbid_mutation()` raises
      `immutable_row` on UPDATE/DELETE for these two tables.
  - `services.pipelines.install_seed_pipelines(session, org_id: UUID, actor_id: UUID | None) -> dict[str, UUID]`
    returns `slug → pipeline_version_id`. For each seed it inserts the
    template (`is_builtin=true`), version 1 and the forms. It re-runs the
    validator with the org's role keys and writes an audit row.
  - `services.pipelines.get_version(session, version_id) -> LoadedVersion(id, definition: PipelineDefinition, forms: dict[str, FormDefinitionDoc], form_ids: dict[str, UUID])`,
    with an in-process LRU cache keyed by version id. This is safe because
    versions are immutable.

- [ ] **Step 1: Write failing tests.**

```python
async def test_new_tables_have_forced_rls(owner_conn): ...           # covered by extending ORG_SCOPED_TABLES
async def test_pipeline_version_update_blocked_even_for_owner(owner_conn, org_a):
    with pytest.raises(DBAPIError, match="immutable_row"): ...UPDATE pipeline_versions SET definition='{}'
async def test_stage_transitions_append_only_for_app(app_conn, ...): ... # permission denied on UPDATE
async def test_create_org_installs_both_seeds(owner_session): ...   # two templates, two versions, 8 form defs
async def test_get_version_parses_definition(...): ...
async def test_unique_application_per_job_candidate(...): ...       # IntegrityError
```

- [ ] **Step 2: Run them and confirm they fail.**
  `uv run pytest tests/test_engine_rls.py tests/test_rls.py tests/test_orgs.py -v`.
  Expected: FAIL.
- [ ] **Step 3: Implement** the migration and models (and the downgrade), the
  repositories and the services.
- [ ] **Step 4: Run the tests and confirm they pass.** Then check the
  migration round-trip: `alembic downgrade -1 && alembic upgrade head`.
- [ ] **Step 5: Commit:** `feat(db): add engine tables with immutable versions and per-org seed install`.

### Task 6: Scope module, jobs, candidates, applications

**Files:**
- Create: `server/openflow/services/{scope,jobs,candidates,applications}.py`, `server/openflow/repositories/{jobs,candidates,applications,transitions}.py`, `server/openflow/schemas/{jobs,candidates,applications}.py`, `server/openflow/api/routers/{jobs,candidates,applications,pipelines}.py`, `server/tests/test_{scope,jobs,candidates,applications}.py`

**Interfaces:**
- Consumes: `Principal`, `require` and `audit.record` (Phase 1);
  `get_version` (Task 5).
- Produces:
  - `services.scope`:
    - `job_scope_clause(principal, permission: str) -> ColumnElement[bool]`:
      a SQLAlchemy filter on `jobs`. For `all` it is `true()`. For
      `assigned` it is `EXISTS job_team(job_id=jobs.id, user_id=me)`. For
      `own` it is `jobs.created_by = me`.
    - `application_scope_clause(principal, permission)` does the same via the
      application's job, with `own` meaning `applications.created_by`.
    - `submission_scope_clause(principal, permission)`, where `own` means
      `evaluator_id`.
    - `assert_application_in_scope(session, principal, permission, application_id) -> None`
      raises `NotFound` when the application is invisible (another org via
      RLS) and `Forbidden("out_of_scope")` when the permission scope excludes
      it.
  - Routes, each with `require(...)`:
    - `GET /api/jobs` (`job.view`, scope-filtered);
    - `POST /api/jobs` (`job.create`; body `{title, department, location, headcount, pipeline_version_id, opens_at?, closes_at?}`; status starts `draft`);
    - `GET /api/jobs/{id}` (`job.view`);
    - `PATCH /api/jobs/{id}` (`job.edit`; field `status` needs `job.close_reopen`; allowed status transitions `draft→open`, `open→closed`, `closed→open`);
    - `PUT /api/jobs/{id}/team` (`job.manage_team`; body `{user_ids}`; the users must be in the org);
    - `POST /api/candidates` (`candidate.create`; a duplicate email gives 409 `duplicate_candidate`, `details.candidate_id`);
    - `GET /api/candidates/{id}` (`candidate.view`; `email` and `phone` are only present with `candidate.view_sensitive`, otherwise null);
    - `POST /api/applications` (`candidate.create`, plus the job in `application.view` scope; the job must be `open`, else 422 `job_not_open`; a duplicate gives 409 `duplicate_application`). It pins the job's `pipeline_version_id`, sets `current_stage_key="applied"` and `version=1`, and inserts the transition `NULL → applied`;
    - `GET /api/pipeline-versions/{id}` (`pipeline.view`): the definition plus forms.
  - Every write records an audit entry.

- [ ] **Step 1: Write failing tests**, using fixtures `org_a`/`org_b` with
  users per preset (`login_as(role_key)` helper) and an open job on each seed.

```python
async def test_evaluator_sees_only_assigned_jobs(...): ...
async def test_hiring_manager_cannot_create_job(...): ...           # 403 missing_permission
async def test_create_application_writes_applied_transition(...): ...
async def test_application_on_draft_job_rejected(...): ...          # 422 job_not_open
async def test_duplicate_candidate_email_409_with_id(...): ...
async def test_sensitive_fields_hidden_without_permission(...): ...  # evaluator gets email None
async def test_org_b_application_is_404_for_org_a(...): ...
async def test_job_status_transition_rules(...): ...                # draft→closed rejected 422
```

- [ ] **Step 2: Run them and confirm they fail, implement, then run them again
  and confirm they pass.**
  `uv run pytest tests/test_scope.py tests/test_jobs.py tests/test_candidates.py tests/test_applications.py -v`,
  plus `tests/test_route_coverage.py`.
- [ ] **Step 3: Commit:** `feat(api): add scoped jobs, candidates and applications`.

### Task 7: Move service

**Files:**
- Create: `server/openflow/services/moves.py`, `server/openflow/schemas/moves.py`, `server/tests/test_moves.py`
- Modify: `server/openflow/api/routers/applications.py` (add `POST /api/applications/{id}/moves`)

**Interfaces:**
- Consumes: `get_version`, `allowed_targets`, `forward_targets`,
  `evaluate_gate` and the `scope` module.
- Produces:
  - `move_application(session, principal, *, application_id: UUID, to_stage: str, expected_version: int, reason: str | None, override_gate: bool = False) -> MoveResult(application_id, from_stage, to_stage, version, gate_overridden)`.
  - Order of checks (spec "Move service"):
    1. `SELECT … FOR UPDATE` (RLS; missing → 404);
    2. version → 409 `version_conflict`;
    3. `to_stage in allowed_targets` → else 422 `transition_not_allowed`;
    4. the permission key by target (`not_selected`→`application.reject`,
       `withdrawn`→`application.withdraw_on_behalf`, else
       `application.move`) → 403 `missing_permission`; scope → 403
       `out_of_scope`; for non-`withdrawn` targets, the stage role check
       against the current stage's `allowed_roles` (empty list = any) → 403
       `stage_role_not_allowed`;
    5. the gate, only if `to_stage in forward_targets(current)`. It loads
       every submission of the forms the gate references for this
       application → 422 `gate_failed` with `details.reasons`. With
       `override_gate`, it requires `application.override_gate` (403) and a
       non-blank reason (422 `override_reason_required`);
    6. reject (`not_selected`) also requires a non-blank reason → 422
       `reason_required`;
    7. insert the transition, set `current_stage_key` and `version += 1`,
       and write the audit entry.
  - Route body `{to_stage, expected_version, reason?, override_gate?}` →
    200 `MoveResult`.
  - `services.applications.allowed_moves_for(principal, loaded_version, application) -> list[AllowedMove{to_stage, name, requires_reason, gate_ok: bool | None}]`:
    the UI hint for this principal.

- [ ] **Step 1: Write failing tests.**

```python
async def test_move_forward_with_passing_gate(...): ...             # 200, version 2, transition row
async def test_disallowed_transition_422(...): ...
async def test_gate_failed_422_with_reasons(...):
    assert response.json()["error"]["details"]["reasons"] == ["No submissions for form 'deped_qs_eval'"]
async def test_backward_move_skips_gate(...): ...                   # waitlist → ranking
async def test_reject_needs_reason_and_permission(...): ...
async def test_stage_role_not_allowed_403(...): ...                 # recruiter at initial_eval (roles hr_admin, evaluator)
async def test_out_of_scope_403(...): ...                           # evaluator not on job_team
async def test_stale_version_409(...): ...
async def test_override_gate_requires_permission_and_reason(...): ...
async def test_override_gate_recorded(...): ...                     # gate_overridden true + audit row
async def test_move_from_terminal_rejected(...): ...                # hired → anything 422
async def test_concurrent_moves_one_wins(app_engine, ...):           # Review Focus
    results = await asyncio.gather(move_in_new_session(...), move_in_new_session(...), return_exceptions=True)
    assert sorted(type(r).__name__ for r in results) == ["Conflict", "MoveResult"]
    assert await transition_count(application_id) == 2               # applied + one move
```

- [ ] **Step 2: Run them and confirm they fail, implement, then run them again
  and confirm they pass.** `uv run pytest tests/test_moves.py -v`.
- [ ] **Step 3: Commit:** `feat(engine): add move service enforcing transition, gate, permission and version`.

### Task 8: Submissions

**Files:**
- Create: `server/openflow/services/submissions.py`, `server/openflow/repositories/submissions.py`, `server/openflow/schemas/submissions.py`, `server/tests/test_submissions.py`
- Modify: `server/openflow/api/routers/applications.py`

**Interfaces:**
- Consumes: `validate_submission`, `get_version` and the scope module.
- Produces:
  - `POST /api/applications/{id}/submissions` (`evaluation.submit`). Body
    `{stage_key, data}`.
    - The stage must equal `current_stage_key`, else 422
      `stage_not_current`.
    - The stage must have a form, else 422 `stage_has_no_form`.
    - The stage role check applies.
    - Validation errors → 422 `invalid_submission` with
      `details.fields: [{path, message}]`.
    - It upserts on `(application_id, stage_key, evaluator_id)`. An update
      needs `evaluation.edit_after_submit`, else 403.
    - It writes an audit entry.
  - `GET /api/applications/{id}/submissions` (`evaluation.view_own`):
    - your own submissions always;
    - others' only with `evaluation.view_others`, within scope.
    - Each item is `{id, stage_key, form_key, evaluator: {id, display_name}, data, submitted_at, updated_at}`.

- [ ] **Step 1: Write failing tests.**

```python
async def test_submit_valid_form(...): ...
async def test_invalid_submission_field_paths(...): ...       # details.fields[0].path == "criteria.education.reason"
async def test_submit_for_non_current_stage_rejected(...): ... # Review Focus
async def test_resubmit_requires_edit_after_submit(...): ...
async def test_evaluator_cannot_see_others(...): ...           # sees only own
async def test_hiring_manager_sees_others(...): ...
```

- [ ] **Step 2: Run them and confirm they fail, implement, then run them again
  and confirm they pass.** `uv run pytest tests/test_submissions.py -v`.
- [ ] **Step 3: Commit:** `feat(engine): add stage form submissions with schema validation`.

### Task 9: Board and application detail, `seed-demo`, end-to-end API tests

**Files:**
- Create: `server/openflow/services/board.py`, `server/openflow/schemas/board.py`, `server/tests/test_board.py`, `server/tests/test_e2e_pipelines.py`
- Modify: `server/openflow/api/routers/{jobs,applications}.py`, `server/openflow/cli.py` (`seed-demo`)

**Interfaces:**
- Produces:
  - `GET /api/jobs/{id}/board` (`application.view`, scope-filtered). Returns
    `{job, columns: [{stage_key, name, milestone, applications: [{id, candidate_name, days_in_stage, version}]}]}`.
    The columns are `applied`, then the definition stages in order, then
    `hired`, `not_selected` and `withdrawn`. `days_in_stage` comes from the
    latest transition `at`.
  - `GET /api/applications/{id}` (`application.view`). Returns
    `{id, version, current_stage_key, job, candidate, history: [{from_stage, to_stage, actor, reason, gate_overridden, at}], allowed_moves, current_form: {key, json_schema, ui_schema} | null}`.
  - `openflow seed-demo`:
    - creates orgs `demo-a` and `demo-b` (emails `<role>@demo-a.test`,
      password printed once);
    - creates one user per preset;
    - opens one job per seed, with the evaluator and hiring_manager on
      `job_team` of the DepEd job only;
    - creates 6 candidates per job at varied stages, via the services, so
      the transitions are real.
    - It is idempotent: it exits 1 with a message if `demo-a` exists.

- [ ] **Step 1: Write failing tests.**

```python
async def test_board_columns_in_definition_order(...): ...
async def test_evaluator_board_only_assigned_jobs(...): ...   # Review Focus: 403 out_of_scope on tech job board
async def test_application_detail_lists_allowed_moves(...): ...
async def test_deped_applicant_to_hired(client, ...):
    # recruiter creates candidate + application; evaluator submits QS (all QUALIFIED) → move assessment;
    # submit assessment → ranking → appointment → hired; history has 6 rows
async def test_deped_disqualified_blocked_then_rejected(...): ...
async def test_tech_applicant_to_hired(...): ...              # two interviewers avg ≥ 3.5
async def test_tech_single_interviewer_blocked(...): ...
def test_seed_demo_runs_once(cli_runner, ...): ...            # second run exit_code 1
```

- [ ] **Step 2: Run them and confirm they fail, implement, then run the full
  suite and confirm it passes.**
  `uv run pytest -q && uv run ruff check . && uv run pyright`.
- [ ] **Step 3: Commit:** `feat(api): add job board, application detail, seed-demo and e2e pipeline tests`.

### Task 10: Frontend: jobs list, board, application panel, form renderer

**Files:**
- Create: `web/src/features/jobs/{JobsPage.tsx,queries.ts}`, `web/src/features/board/{BoardPage.tsx,BoardColumn.tsx,ApplicationCard.tsx,queries.ts}`, `web/src/features/application/{ApplicationPanel.tsx,MoveButtons.tsx,History.tsx,queries.ts}`, `web/src/features/forms/{FormRenderer.tsx,widgets/*.tsx,schema.ts}`, tests `*.test.tsx`
- Modify: `web/src/routes/router.tsx` (`/jobs`, `/jobs/:jobId`, `/jobs/:jobId/applications/:applicationId`)

**Interfaces:**
- Consumes: the API from Tasks 6–9.
- Produces:
  - `FormRenderer({jsonSchema, uiSchema, defaultValues, readOnly, onSubmit, serverErrors})`.
    It renders the fields sorted by `ui.order` for the 7 widgets.
    `pass_fail_reason` shows the reason input when DISQUALIFIED, and requires
    it. `serverErrors` (`[{path, message}]`) maps onto the RHF field errors.
  - Query keys:
    - `['jobs']`;
    - `['board', jobId]`;
    - `['application', applicationId]`;
    - `['submissions', applicationId]`.
    A move mutation invalidates the board and the application.
  - `MoveButtons` shows the API's `allowed_moves`. It prompts for a reason
    when `requires_reason`. On 422 `gate_failed` it lists `details.reasons`
    inline. On 409 it shows "Someone else moved this applicant. Reload to see
    the latest." with a reload button. When the user has
    `application.override_gate` (from `useMe`), a failed gate offers
    "Override with reason".

- [ ] **Step 1: Write failing tests.**

```tsx
it("renders score_1_5 as five options and submits the number", ...);
it("pass_fail_reason requires reason when DISQUALIFIED", ...);
it("maps server field errors to inputs", ...);                // path "criteria.education.reason"
it("checklist submits selected items array", ...);
it("MoveButtons shows gate reasons on 422", ...);
it("MoveButtons shows reload message on 409", ...);
it("board renders loading, error and empty states", ...);
```

- [ ] **Step 2: Run them and confirm they fail, implement, then run them again
  and confirm they pass.**
  `cd web && npx vitest run && npx tsc --noEmit && npx eslint .`.
- [ ] **Step 3: Manual check.**
  - Run `openflow seed-demo` and log in as `recruiter@demo-a.test`. Move one
    DepEd applicant to hired.
  - Log in as `evaluator@demo-a.test`. Confirm the Tech job isn't listed and
    others' scores are hidden.
  - Take screenshots for the PR.
- [ ] **Step 4: Commit:** `feat(web): add jobs list, pipeline board, application panel and form renderer`.

### Task 11: Decisions, retro, review, PR

- [ ] **Step 1: Write the ADRs.** `docs/decisions/0006-gate-dsl.md`,
  `0007-forms-versioned-with-pipeline.md` and `0008-milestones.md`, plus
  `docs/decisions/phase-2-retro.md`, which includes the "ENUM → engine"
  interview story with RSP references.
- [ ] **Step 2: Run the full verification.** `nix flake check -L 2>&1 | tail -n 30`.
  Rebuild `serverImage`, run Compose, then `seed-demo` inside the container,
  and smoke-test one move via `curl`.
- [ ] **Step 3: Run the `spec-reviewer` subagent** on the diff against
  `main`, with this plan and the spec's Phase 2 section. Fix the blocking
  gaps.
- [ ] **Step 4: Commit, ask before pushing, open the PR** with
  `--body-file`, then post the inline review.
