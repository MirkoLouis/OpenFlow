# Phase 3a: Error Taxonomy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every error in OpenFlow (API, services, CLI) is one registered
code with a kind, a retryable flag and an origin (module and function).
That information shows up in API responses, logs and CLI output, so any
failure traces back to its cause.

**Architecture:**
- **One catalog.** `core/error_catalog.py` declares every `ErrorSpec`
  once.
- **One exception type.** `core.errors.AppError(spec, ...)` is the only
  application exception type. It captures the raise site as its origin.
- **Handlers.** The FastAPI handlers render the extended envelope and log
  the taxonomy fields. Unexpected exceptions become `internal.unexpected`,
  except database connectivity failures, which become
  `dependency.database_unavailable`. Both record the innermost `openflow`
  frame as their origin.
- **Guard tests.** These keep raw string codes and non-taxonomy raises out
  of `services/`, `api/`, `repositories/`, `core/` and `cli.py`.

**Tech Stack:** FastAPI, structlog, Typer, pytest (`ast` for the guard
tests), React/TypeScript (frontend code switch).

**Spec:** `docs/superpowers/specs/2026-12-05-phase-3-background-work-design.md`
(section "Error taxonomy (slice 3a, whole app)").

## Global Constraints

- **Fields.** Each error has a stable `code` (dotted `<area>.<name>`, lower
  snake case), a `kind`, `retryable`, an HTTP status and an `origin`
  (`module`, `function`).
- **Kinds.** `validation`, `not_found`, `permission`, `conflict`,
  `internal`, `dependency`, plus `rate_limited`.
  - Plan amendment: the spec's list has no home for 429 responses.
    `rate_limited` is retryable and carries `Retry-After`.
  - Authentication failures (401) use kind `permission` with status 401.
- **Retry rule.** `dependency` defaults to `retryable=true`. A permanent
  dependency rejection is registered with `retryable=false`. Every other
  kind is `retryable=false`, except `rate_limited`.
- **API envelope:**
  `{"error": {"code", "message", "details", "kind", "retryable", "origin": {"module", "function"}, "request_id"}}`.
  When `settings.expose_internal_origin` is false (the default), responses
  for `internal` errors set `origin.function` to `null`. Logs always carry
  it. Dev (`nix/dev-env.nix`) and the test settings set it to true.
- **Logs.** Every error log line carries `code`, `kind`, `retryable`,
  `origin_module`, `origin_function`, `request_id` and `org_id` (`null`
  when unauthenticated). Status 5xx logs at error level, 4xx at warning.
- **CLI.** Commands print `Error [<code>]: <message>` to stderr. The exit
  code comes from the kind:
  - `validation` 2
  - `not_found` 3
  - `permission` 4
  - `conflict` 5
  - `dependency` 6
  - `rate_limited` 7
  - `internal` 1
- **Code renames pinned by this plan.** Other existing codes follow the
  same `<area>.<name>` rule, and the builder picks the names. Every rename
  goes in the ADR table.

  | old | new |
  |---|---|
  | `gate_failed` | `move.gate_failed` |
  | `version_conflict` | `move.version_conflict` |
  | `transition_not_allowed` | `move.transition_not_allowed` |
  | `invalid_submission` | `submission.invalid` |
  | `missing_permission` | `authz.missing_permission` |
  | `out_of_scope` | `authz.out_of_scope` |
  | `stage_role_not_allowed` | `authz.stage_role_not_allowed` |
  | `not_authenticated` | `auth.not_authenticated` |
  | `invalid_credentials` | `auth.invalid_credentials` |
  | `not_found` | `resource.not_found` |
  | `validation_error` (request body/params) | `request.validation_error` |
  | `internal_error` | `internal.unexpected` |
  | `database_unavailable` | `dependency.database_unavailable` (503, retryable) |
  | `demo_exists` | `demo.exists` |
  | Starlette status codes (`STATUS_CODE_NAMES`) | `http.<old name>` (e.g. `http.method_not_allowed`) |

- Follow the project CLAUDE.md conventions:
  - 4-space indent;
  - a comment on every function, loop and conditional;
  - no duplicated logic;
  - error handling lives only in `core/`;
  - Conventional Commits with `Co-Authored-By` as the only trailer.

## Review Focus

- **Database down mid-request.** SQLAlchemy `OperationalError` or
  `InterfaceError` should be a 503 `dependency.database_unavailable`
  (retryable), not a 500 `internal.unexpected`. Pinned in Task 1
  (`test_database_error_is_dependency`).
- **Error raised inside a FastAPI dependency** (auth, `require`): the
  origin still names the raising function, not the handler. Pinned in
  Task 1 (`test_origin_from_dependency`).
- **`request_id` in the body:** it equals the `X-Request-ID` response
  header for app errors and for unexpected 500s. Pinned in Task 1
  (`test_request_id_in_body_matches_header`).
- **Frontend meets a code it doesn't know** (from an older or newer
  server): it falls back to the server message, then to a generic one,
  and never shows an empty error. Pinned in Task 3
  (`it("unknown code falls back to message")`).
- **Error during a CLI command before the DB connects** (wrong URL): the
  CLI prints `Error [dependency.database_unavailable]: …`, exits 6 and
  shows no traceback. Pinned in Task 2
  (`test_cli_database_unreachable_exit_6`).

---

## File map

```
server/openflow/core/error_catalog.py   # new: ErrorSpec instances, the single registry
server/openflow/core/errors.py          # ErrorSpec, ErrorKind, AppError(spec), origin capture, handlers, envelope
server/openflow/core/config.py          # + expose_internal_origin: bool = False
server/openflow/core/authz.py           # bind org_id to the log context when a principal resolves
server/openflow/cli.py                  # kind -> exit code, "Error [code]: message"
server/openflow/**                      # retrofit every raise site
server/tests/test_errors.py             # new: envelope, origin, logging, handlers
server/tests/test_error_guards.py       # new: AST guards + catalog integrity
server/tests/**                         # updated code assertions
nix/dev-env.nix                         # EXPOSE_INTERNAL_ORIGIN=true for dev
web/src/lib/apiClient.ts, apiErrors.ts  # envelope fields, new codes
web/src/**                              # code switches
docs/decisions/0009-error-taxonomy.md   # new ADR with the rename table
```

### Task 1: Taxonomy core and backend retrofit

**Files:**
- Create: `server/openflow/core/error_catalog.py`, `server/tests/test_errors.py`
- Modify: `server/openflow/core/errors.py`, `server/openflow/core/config.py`, `server/openflow/core/authz.py`, every module under `server/openflow/` that raises or catches `AppError` or its subclasses, and the server tests asserting codes or exception classes
- Modify: `nix/dev-env.nix` (adds `EXPOSE_INTERNAL_ORIGIN="true"` to the shared env)

**Interfaces:**
- Produces:
  - `ErrorKind = Literal["validation","not_found","permission","conflict","internal","dependency","rate_limited"]`.
  - `@dataclass(frozen=True) ErrorSpec(code: str, kind: ErrorKind, http_status: int, message: str, module: str, retryable: bool | None = None)`.
    - `retryable=None` resolves from the kind: `dependency` and
      `rate_limited` are true, everything else is false.
    - `__post_init__` validates the code pattern
      `^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$`.
  - `error_catalog.py`:
    - module-level `ErrorSpec` constants named after the code
      (`MOVE_GATE_FAILED = ErrorSpec("move.gate_failed", ...)`);
    - `CATALOG: Mapping[str, ErrorSpec]`, built from all constants. A
      duplicate code raises at import.
  - `AppError(spec: ErrorSpec, message: str | None = None, details: dict | None = None, *, headers: dict[str, str] | None = None, cause_origin: Origin | None = None)`.
    - Attributes: `spec`, `code`, `kind`, `retryable`, `status`,
      `message` (defaults to `spec.message`), `details`, `headers`,
      `origin`.
    - `Origin = NamedTuple(module: str, function: str)`, captured in
      `__init__` from the first stack frame outside `openflow.core.errors`.
      `function` is `f"{frame.f_globals['__name__']}.{code.co_qualname}"`.
      `module` is `spec.module`.
  - `origin_of_exception(exc: BaseException) -> Origin`: the innermost
    traceback frame whose `__name__` starts with `openflow.`. Used for
    unexpected exceptions, where module is `internal`.
  - `error_body(err: AppError, request_id: str | None, expose_internal_origin: bool) -> dict`:
    builds the envelope in the Global Constraints.
  - `log_app_error(err: AppError, **context) -> None`: one structlog event
    `app_error` with the logging fields.
  - Settings: `expose_internal_origin: bool = False` (env
    `EXPOSE_INTERNAL_ORIGIN`). The test settings fixture sets it to true.
  - The subclasses `NotFound`, `Forbidden`, `Unauthorized`, `Conflict`,
    `TooManyRequests` and `ValidationFailed` are deleted. Every raise
    site uses `AppError(error_catalog.X, …)`.
  - `TooManyRequests`'s `Retry-After` header is passed via `headers`.
  - Callers that matched on a subclass now match on `err.kind` or
    `err.code`. Example: `services/orgs.conflict_for` and
    `services/demo.py`'s `DEMO_CONFLICT_CODES`.

- [ ] **Step 1: Write failing tests** in `server/tests/test_errors.py`,
  using a tiny test-only router mounted on the app fixture (or existing
  routes where one fits):

```python
def test_spec_rejects_bad_code(): with pytest.raises(ValueError): ErrorSpec("Bad", "validation", 422, "m", "x")
def test_retryable_defaults_from_kind():
    assert ErrorSpec("a.b", "dependency", 503, "m", "x").retryable is True   # resolved value
    assert ErrorSpec("a.c", "conflict", 409, "m", "x").retryable is False
def test_catalog_codes_unique_and_match_names(): ...           # every constant's name == code upper-snaked
async def test_app_error_envelope(client):                     # GET a route raising MOVE_GATE_FAILED-like spec
    body = (await client.get(...)).json()["error"]
    assert body["code"] == "move.gate_failed" and body["kind"] == "validation" and body["retryable"] is False
    assert body["origin"] == {"module": "move", "function": "tests.test_errors.raise_gate_failed"}
    assert body["request_id"]
async def test_request_id_in_body_matches_header(client): ...  # app error and unexpected 500
async def test_unexpected_error_origin_and_code(client):        # route raising RuntimeError
    body = r.json()["error"]; assert r.status_code == 500 and body["code"] == "internal.unexpected"
    assert body["origin"]["function"].endswith("boom")          # expose_internal_origin=True in tests
async def test_internal_origin_hidden_in_production(client_production): # settings.expose_internal_origin=False
    assert body["origin"]["function"] is None and body["origin"]["module"] == "internal"
async def test_database_error_is_dependency(client):            # route raising sqlalchemy OperationalError
    assert r.status_code == 503 and body["code"] == "dependency.database_unavailable" and body["retryable"] is True
async def test_origin_from_dependency(client):                  # unauthenticated GET /api/jobs
    assert body["code"] == "auth.not_authenticated" and body["origin"]["function"].startswith("openflow.core.authz.")
async def test_error_logged_with_taxonomy_fields(client, capture_logs):  # structlog.testing.capture_logs
    event = next(e for e in logs if e["event"] == "app_error")
    assert {"code","kind","retryable","origin_module","origin_function","request_id","org_id"} <= event.keys()
async def test_org_id_bound_in_error_log(client_logged_in, capture_logs): ...  # authenticated 4xx carries org_id
async def test_rate_limited_kind_and_retry_after(client): ...   # existing login limiter → code auth.too_many_attempts, kind rate_limited, retryable True, Retry-After header
```

- [ ] **Step 2: Run the tests and confirm they fail.**
  `cd server && nix develop -c uv run pytest tests/test_errors.py -q`.
  Expected: an ImportError on `ErrorSpec` or `error_catalog`.
- [ ] **Step 3: Implement the core.** Build `ErrorSpec`, the catalog,
  `AppError`, origin capture, the handlers (app error, HTTP exception,
  request validation, SQLAlchemy `OperationalError`/`InterfaceError` →
  `dependency.database_unavailable`, catch-all), logging, the setting,
  and the `org_id` log-context binding where `authz` resolves the
  principal.
- [ ] **Step 4: Retrofit every raise site** to `AppError(error_catalog.X, …)`.
  Inventory them with
  `grep -rnE "AppError\(|NotFound\(|Forbidden\(|Unauthorized\(|Conflict\(|TooManyRequests\(|ValidationFailed\(|code=" server/openflow`.
  Give every distinct current code (including the defaults of the
  deleted subclasses, and the `slug_taken`, `email_taken` and `bad_origin`
  codes) a catalog entry. Apply the pinned renames, and follow the naming
  rule for the rest.
- [ ] **Step 5: Update the server tests** that assert old codes or
  exception class names. The concurrency test's
  `["Conflict", "MoveResult"]` becomes a check on `err.code`. Then confirm
  the whole suite passes:
  `nix develop -c uv run pytest -q && nix develop -c uv run ruff check . && nix develop -c uv run pyright`.
- [ ] **Step 6: Commit:** `feat(core): add error taxonomy and retrofit backend errors`.

### Task 2: Guard tests and CLI taxonomy

**Files:**
- Create: `server/tests/test_error_guards.py`
- Modify: `server/openflow/cli.py`, plus the CLI exit-code assertions in `server/tests/test_orgs.py` and `server/tests/test_e2e_pipelines.py`

**Interfaces:**
- Consumes: `ErrorSpec`, `CATALOG`, `AppError` and `origin_of_exception`
  from Task 1.
- Produces: `cli.exit_code_for(kind: ErrorKind) -> int`, following the
  Global Constraints mapping, and `cli.fail_with(err: AppError) -> typer.Exit`.
  - Unexpected exceptions in commands become `internal.unexpected`.
  - A SQLAlchemy connectivity error becomes
    `dependency.database_unavailable` (exit 6).
  - The previous `fail` and `first_line` helpers are replaced, so nothing
    is duplicated.

- [ ] **Step 1: Write failing tests.**

```python
def test_no_string_codes_in_app_error_calls():        # ast: every AppError(...) first arg is error_catalog.<NAME> or a Name bound to an ErrorSpec
def test_no_non_taxonomy_raises():                    # ast over services/, api/, repositories/, core/, cli.py:
    # allowed: bare `raise`, `raise AppError(...)`, `raise <name>` re-raise, `raise typer.Exit(...)`,
    # `raise ... from ...` of those; anything else (e.g. `raise ValueError(...)`) fails with file:line
def test_every_catalog_spec_is_used():                # each CATALOG code referenced somewhere under openflow/ (no dead codes)
def test_catalog_modules_are_known_areas():           # spec.module ∈ the area set declared in error_catalog (one source)
def test_cli_error_format_and_exit_code(cli_database_env):   # seed-demo twice → second: "Error [demo.exists]:" and exit 5
def test_cli_database_unreachable_exit_6(monkeypatch):  # MIGRATION_DATABASE_URL to a closed port → "Error [dependency.database_unavailable]:", exit 6, no "Traceback"
```

- [ ] **Step 2: Run them and confirm they fail.**
  `nix develop -c uv run pytest tests/test_error_guards.py -q`.
- [ ] **Step 3: Implement the CLI mapping.** Fix any raise the guards flag
  by turning it into a catalog entry; a raise is only allowlisted when it
  is a deliberate re-raise. Update the existing CLI tests that expected
  exit 1 so they expect the mapped code: conflicts give 5, and validation
  errors such as the short password give 2.
- [ ] **Step 4: Run the full suite + ruff + pyright and confirm they pass.**
- [ ] **Step 5: Commit:** `feat(cli): map errors to taxonomy codes and exit codes; add guard tests`.

### Task 3: Frontend envelope and codes

**Files:**
- Modify: `web/src/lib/apiClient.ts` (`ApiError` gains `kind`, `retryable`, `origin`, `requestId`), `web/src/lib/apiErrors.ts`, every `hasErrorCode(…, "<old>")` and code comparison under `web/src/`, and the tests and fixtures that use old codes

**Interfaces:**
- Consumes: the envelope from Task 1, and the pinned renames.
- Produces:
  - `ApiError { status, code, message, details, kind?: string, retryable?: boolean, origin?: {module: string, function: string | null}, requestId?: string }`.
    The fields are optional, so an older server still parses.
  - `errorMessage(error, fallback)` keeps its contract: the server
    message, else the fallback.
  - A shared `ERROR_CODES` constant object in `apiErrors.ts` holds the
    codes the UI switches on, so no raw strings are scattered.

- [ ] **Step 1: Write and update failing tests:**

```tsx
it("parses kind, retryable, origin and request id from the envelope", ...);   // apiClient.test.ts
it("unknown code falls back to message", ...);                                // errorMessage with code "x.unknown"
it("MoveButtons shows gate reasons on 422 move.gate_failed", ...);             // existing test, new code
it("MoveButtons shows reload message on 409 move.version_conflict", ...);
it("StageForm treats 403 authz.missing_permission as no submissions", ...);
```

- [ ] **Step 2: Run them and confirm they fail.** `cd web && nix develop -c npx vitest run`.
- [ ] **Step 3: Implement.** Replace every old code string with the
  matching `ERROR_CODES` entry. Search for them with
  `grep -rnE "\"(gate_failed|version_conflict|invalid_submission|missing_permission|invalid_credentials|not_authenticated|not_found|validation_error)\"" web/src`.
  When it is done, the grep returns nothing outside `apiErrors.ts`.
- [ ] **Step 4: Run the checks and confirm they pass.**
  `nix develop -c npx vitest run && nix develop -c npx tsc --noEmit && nix develop -c npx eslint .`.
- [ ] **Step 5: Commit:** `feat(web): read taxonomy error envelope and new codes`.

### Task 4: ADR, end-to-end check, PR

**Files:**
- Create: `docs/decisions/0009-error-taxonomy.md`
- Modify: `AI_DISCLOSURE.md` (adds an "Agent sessions" row)

- [ ] **Step 1: Write ADR 0009.** It covers:
  - context: the author's rule that every failure is traceable to a
    function, module or link;
  - the decision: kinds, the retry rule, the envelope, origin capture,
    production redaction, logging fields and CLI exit codes;
  - alternatives rejected: per-module exception hierarchies, and numeric
    error codes;
  - the complete old → new code table, generated from the catalog;
  - consequences: frontend and API clients must switch codes;
  - the `## AI Assistance` section from CLAUDE.md.
- [ ] **Step 2: Do a manual end-to-end check** with `nix run .#dev`:
  - a stale-version move in the UI shows the reload prompt;
  - a gate failure lists the reasons;
  - `curl` a 404 route and an unauthenticated `GET /api/jobs`, and check
    that the envelopes carry `kind`, `retryable`, `origin` and
    `request_id`;
  - the API log shows a matching `app_error` line with `org_id`.
- [ ] **Step 3: Run `nix flake check -L 2>&1 | tail -n 20`**, then commit
  `docs: add adr 0009 error taxonomy` together with the AI_DISCLOSURE row.
- [ ] **Step 4: Run the `spec-reviewer` subagent** on the diff against
  `main`, with this plan and the spec's 3a section. Fix any blocking gaps.
- [ ] **Step 5: Ask before pushing.** Then open the PR with `--body-file`.
  The branch also carries the phase 3 spec commit. Post the inline review,
  since the diff will be well over 100 lines.
