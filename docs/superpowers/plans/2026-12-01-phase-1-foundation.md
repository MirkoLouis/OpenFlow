# OpenFlow Phase 1 (Foundation) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a runnable OpenFlow skeleton:
- a Nix dev shell with project-local Postgres 18;
- a FastAPI backend with cookie-session auth;
- org isolation enforced by RLS;
- a permission registry with a route-coverage test, and preset roles;
- a React login/shell;
- one Nix-built server image runnable with Docker Compose.

**Architecture:** layered FastAPI app (`routers → services → repositories`)
on async SQLAlchemy 2.x.
- Every request runs in one transaction that sets `app.org_id` via
  `set_config(..., true)`.
- Postgres RLS (ENABLE + FORCE) isolates orgs.
- The app connects as `openflow_app` (DML only, no BYPASSRLS). Migrations and
  the CLI use `openflow_owner`.
- The frontend is Vite/React/TS. In production FastAPI serves the built SPA.

**Tech Stack:**
- Backend: Python 3.14, uv, FastAPI, Pydantic v2, pydantic-settings,
  SQLAlchemy 2.x async + psycopg 3, Alembic, argon2-cffi, structlog, typer.
- Tests and checks: pytest, pytest-asyncio, httpx, ruff, pyright.
- Frontend: Node 22, Vite, React 19, TypeScript strict, Tailwind, React Router,
  TanStack Query, React Hook Form, Zod, Vitest, Testing Library.
- Infrastructure: Nix flake (uv2nix, pyproject-nix, dockerTools),
  process-compose, Postgres 18.

**Spec:** `docs/superpowers/specs/2026-12-01-phases-1-2-foundation-engine-design.md` (sections "Phase 1", "Resolved details"). Background: `docs/blueprint.md`.

## Global Constraints

- Project name `OpenFlow`; Python package `openflow`; CLI `openflow`; DB names `openflow`, `openflow_test`; roles `openflow_owner`, `openflow_app`.
- Python `python314` from Nix with `UV_PYTHON_DOWNLOADS=never`; Node `nodejs_22`; nixpkgs pinned to `nixos-26.11` (verified 2026-12-01: python314 3.14.10, nodejs_22 22.23.5, postgresql_18 18.7); Postgres `postgresql_18` in dev, `postgres:18` image in deploy.
- Dev Postgres: data in `./.pgdata` (git-ignored), listens on `127.0.0.1:54329` + unix socket in `./.pgdata`. Never use apt Postgres or `~/<db>-data`.
- Primary keys `uuid DEFAULT uuidv7()`; timestamps `timestamptz` UTC; `text` not `varchar`; no Postgres ENUM types (use `CHECK`).
- Every org-scoped table: `org_id uuid NOT NULL REFERENCES orgs(id)`, RLS `ENABLE` + `FORCE`, policy `org_isolation` `USING (org_id = current_setting('app.org_id', true)::uuid) WITH CHECK (same)`. Every FK indexed.
- Error response shape: `{"error": {"code": str, "message": str, "details": object|null}}`.
- Session cookie `openflow_session`: HttpOnly, SameSite=Lax, Secure per `COOKIE_SECURE`, Path=/; DB stores SHA-256 of a 32-byte token.
- Env vars (fail fast at startup): `DATABASE_URL`, `MIGRATION_DATABASE_URL`, `SESSION_TTL_HOURS`=12, `COOKIE_SECURE`=true, `LOG_LEVEL`=INFO, `ALLOWED_ORIGINS` (comma-separated), `WEB_DIST_DIR` (optional).
- Code style (CLAUDE.md): 4-space indent everywhere (TS too), a short comment on every function/loop/conditional/section, early returns, no duplicated logic, descriptive names.
- Git: work on `feat/phase-1-foundation`; Conventional Commits with the full body format from global CLAUDE.md; ask before any push.

## Review Focus

- **Request with no session cookie or an expired session on any protected route:** 401 with the error shape, and no DB rows leak. Pinned in Task 6 (`test_expired_session_rejected`) and Task 4 (`test_protected_route_without_session_401`).
- **The same email typed in different case or with whitespace at login:** it must match the same user (citext + strip). Pinned in Task 6 (`test_login_email_case_insensitive`).
- **A request that forgets to set `app.org_id`:** zero rows, never all rows. Pinned in Task 3 (`test_no_context_sees_nothing`).
- **A deep link like `/jobs/123`, or a path with `..`, against the production SPA server:** it serves `index.html` or a 404, never a file outside `dist`. Pinned in Task 8 (`test_spa_fallback_and_traversal`).
- **Running `create-org` twice with the same slug or owner email:** clean error, no half-created org (one transaction). Pinned in Task 5 (`test_create_org_duplicate_is_atomic`).

---

## File map

```
flake.nix, flake.lock, process-compose.yaml, .gitignore, .gitattributes, CLAUDE.md
.github/pull_request_template.md
db/bootstrap.sql                     # roles + databases (dev shell and compose init)
scripts/dev-db.sh                    # initdb/start helper used by shellHook + process-compose
deploy/compose.yaml, deploy/.env.example
server/pyproject.toml, server/uv.lock, server/alembic.ini, server/alembic/env.py, server/alembic/versions/0001_foundation.py
server/openflow/main.py              # create_app()
server/openflow/cli.py               # typer app: create-org, seed-demo (stub until phase 2)
server/openflow/core/{config,db,logging,errors,security,permissions,authz,audit,csrf,rate_limit,spa}.py
server/openflow/models/{base,org,user,role,session,audit}.py
server/openflow/repositories/{orgs,users,roles,sessions,audit}.py
server/openflow/services/{orgs,auth,roles}.py
server/openflow/schemas/{auth,roles,common}.py
server/openflow/api/routers/{health,auth,roles}.py
server/tests/conftest.py, server/tests/test_*.py
web/ (vite scaffold) web/src/lib/{apiClient,queryClient}.ts, web/src/features/auth/*, web/src/routes/*
docs/decisions/0001-*.md … , docs/decisions/phase-1-retro.md
```

---

### Task 1: Repository, Nix dev shell, project-local Postgres

**Files:**
- Create: `flake.nix`, `process-compose.yaml`, `db/bootstrap.sql`, `scripts/dev-db.sh`, `.gitignore`, `.gitattributes`, `CLAUDE.md`, `.github/pull_request_template.md`

**Interfaces:**
- Produces:
  - `nix develop` gives `python3.14`, `uv`, `node` 22, `postgres`/`psql` 18, `process-compose`, `ruff`, `pyright`.
  - `scripts/dev-db.sh start|stop|status` manages `./.pgdata`.
  - After `start`, the DBs `openflow`/`openflow_test` exist with roles `openflow_owner` (LOGIN, owns DBs) and `openflow_app` (LOGIN, NOBYPASSRLS).
  - Dev passwords: `owner_dev` / `app_dev`.
  - `DATABASE_URL=postgresql+psycopg://openflow_app:app_dev@127.0.0.1:54329/openflow`; `MIGRATION_DATABASE_URL` is the same with the owner credentials; `TEST_*` variants point at `openflow_test`. All are exported by the shellHook.

- [ ] **Step 1: Initialize git and commit the docs on `main`.** Run
  `git init -b main`, add `.gitignore` (`.pgdata/`, `.venv/`, `node_modules/`,
  `web/dist/`, `result*`, `.env`, `__pycache__/`), `.gitattributes`
  (`*.sh text eol=lf`) and `docs/`. Make the initial commit
  `docs: add blueprint, phase 1-2 design and plans`. The guardrail asks the user
  to approve this commit on main. Then run `git switch -c feat/phase-1-foundation`.
- [ ] **Step 2: Pin nixpkgs** to `github:NixOS/nixpkgs/nixos-26.11` and run
  `nix flake lock`. Expected: `flake.lock` created.
- [ ] **Step 3: Write `flake.nix`.** Inputs: `nixpkgs`, `pyproject-nix`,
  `uv2nix`, `pyproject-build-systems` (the packages come in Task 8; here only
  `devShells.x86_64-linux.default`). The shellHook exports the env vars above,
  plus `PGDATA=$PWD/.pgdata`, `PGHOST=$PWD/.pgdata`, `PGPORT=54329`.
- [ ] **Step 4: Write `db/bootstrap.sql`.** It must be idempotent (`DO` blocks
  that check `pg_roles` / `pg_database`). It creates both roles, both databases
  owned by `openflow_owner`, enables `citext` in each DB, and runs
  `REVOKE CREATE ON SCHEMA public FROM PUBLIC`.
- [ ] **Step 5: Write `scripts/dev-db.sh`.** `start` runs `initdb` (if
  `.pgdata` is missing; `--auth=scram-sha-256` with a superuser password from
  `PGSUPERPASS=dev`), then
  `pg_ctl -o "-k $PGDATA -p 54329 -c listen_addresses=127.0.0.1" start`, then
  applies `bootstrap.sql` as the superuser.
- [ ] **Step 6: Write `process-compose.yaml`.**
  - Process `db` runs `scripts/dev-db.sh start` in foreground mode
    (`postgres -D`), with a readiness probe `pg_isready`.
  - `migrate` depends on `db` and runs `cd server && uv run alembic upgrade head`.
  - `api` depends on `migrate` and runs uvicorn `--reload` on :8000.
  - `web` runs `npm run dev`.
  - `migrate`, `api` and `web` are disabled with `disabled: true` until Tasks
    2/7 exist. Enable each in its own task.
- [ ] **Step 7: Verify the database comes up.** Run
  `nix develop -c bash -c 'scripts/dev-db.sh start && psql "postgresql://openflow_app:app_dev@127.0.0.1:54329/openflow" -tAc "select current_user, rolbypassrls from pg_roles where rolname=current_user"'`.
  Expected: `openflow_app|f`.
- [ ] **Step 8: Write `CLAUDE.md` and the PR template.**
  - `CLAUDE.md` (from `~/.claude/templates/project-CLAUDE.md` if present):
    commands, layout, the RLS/role rules, and "never use apt Postgres".
  - `.github/pull_request_template.md`: sections Summary, Motivation/context,
    Changes, Design decisions & trade-offs, Verification, Risks & rollback,
    Follow-ups, Closes.
- [ ] **Step 9: Commit:** `chore: add nix dev shell with project-local postgres 18`.

### Task 2: Backend skeleton: config, DB session, logging, errors, health

**Files:**
- Create: `server/pyproject.toml`, `server/openflow/main.py`, `server/openflow/core/{config,db,logging,errors}.py`, `server/openflow/api/routers/health.py`, `server/tests/conftest.py`, `server/tests/test_health.py`, `server/tests/test_config.py`

**Interfaces:**
- Produces:
  - `Settings` (pydantic-settings) and `get_settings() -> Settings`, cached.
  - `create_app(settings: Settings | None = None) -> FastAPI`.
  - `core.db`:
    - `engine_for(url: str) -> AsyncEngine`;
    - `get_session() -> AsyncIterator[AsyncSession]`, a FastAPI dependency
      that opens a transaction, commits on success and rolls back on
      exception;
    - `set_org_context(session: AsyncSession, org_id: UUID) -> None`, which
      runs `SELECT set_config('app.org_id', :org_id, true)`.
  - `core.errors`: `AppError(code: str, message: str, status: int, details: dict | None = None)` and subclasses `NotFound` (404), `Forbidden` (403), `Unauthorized` (401), `Conflict` (409), `ValidationFailed` (422). `install_error_handlers(app)` also maps `RequestValidationError` → 422 `validation_error` and unhandled exceptions → 500 `internal_error` (logged; no traceback in the body).
  - `core.logging`: `configure_logging(level: str)` sets up structlog JSON.
    A `RequestIdMiddleware` reads or creates `X-Request-ID`, binds it to the
    log context and echoes it in the response.
  - Test fixtures in `conftest.py`:
    - `owner_engine` and `app_engine` on `openflow_test`;
    - a session-scoped `migrated_db` that runs `alembic upgrade head` against
      the test DB;
    - `client` (an `httpx.AsyncClient` with `ASGITransport`, base URL
      `http://testserver`, default header `Origin: http://testserver`).
    - The test settings use `ALLOWED_ORIGINS=http://testserver` and
      `COOKIE_SECURE=false`.
    - Each test truncates all org-scoped tables via the owner engine. The
      fixture **aborts** if the DB name isn't `openflow_test`.

- [ ] **Step 1: Create the uv project.** Run `uv init --package --name openflow`
  in `server/` (`requires-python = ">=3.14"`), then `uv add` the runtime deps
  and `uv add --dev` the test and lint deps. Configure ruff
  (`line-length = 100`, 4-space indent) and pyright `strict` for `openflow/`.
- [ ] **Step 2: Write failing tests.**

```python
async def test_health_ok(client):
    response = await client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
    assert response.headers["X-Request-ID"]

def test_settings_fail_fast_without_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)

async def test_unknown_route_uses_error_shape(client):
    response = await client.get("/api/nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
```

- [ ] **Step 3: Run them and confirm they fail.**
  `cd server && uv run pytest tests/test_health.py tests/test_config.py -v`.
  Expected: FAIL (import errors).
- [ ] **Step 4: Implement** config, db, logging, errors, `main.create_app` and
  `GET /api/health`. The health route runs `SELECT 1` and returns
  `{"status":"ok","database":"ok"}`, or 503 `database_unavailable`. Mark it
  public in Task 4.
- [ ] **Step 5: Run the tests and confirm they pass.** Run the same command
  plus `uv run ruff check . && uv run pyright`. Expected: PASS, 0 errors.
- [ ] **Step 6: Enable the `api` process.** Turn it on in
  `process-compose.yaml` and check
  `curl -s localhost:8000/api/health` → `{"status":"ok","database":"ok"}`.
- [ ] **Step 7: Commit:** `feat(server): add fastapi skeleton with config, logging, errors, health`.

### Task 3: Foundation schema, RLS, grants, auth functions

**Files:**
- Create: `server/alembic.ini`, `server/alembic/env.py` (uses `MIGRATION_DATABASE_URL`, async), `server/alembic/versions/0001_foundation.py`, `server/openflow/models/{base,org,user,role,session,audit}.py`, `server/tests/test_rls.py`

**Interfaces:**
- Produces:
  - Tables: `orgs`, `users`, `roles`, `role_grants`, `user_roles`,
    `sessions`, `audit_log`, with the columns from the spec's "Phase 1 tables".
  - SQLAlchemy 2.0 `Mapped[]` models named `Org`, `User`, `Role`, `RoleGrant`,
    `UserRole`, `Session` (class name `UserSession`, to avoid clashing with
    the ORM `Session`) and `AuditLogEntry`.
  - SQL functions:
    - `auth_find_user(p_email citext)` returns
      `TABLE(id uuid, org_id uuid, password_hash text, is_active boolean)`;
    - `auth_resolve_session(p_token_hash bytea)` returns
      `TABLE(user_id uuid, org_id uuid)`.
    - Both are `SECURITY DEFINER`, owned by `openflow_owner`, with
      `SET search_path = public, pg_temp`.
    - `REVOKE ALL ... FROM PUBLIC` and `GRANT EXECUTE ... TO openflow_app`.
  - Grants to `openflow_app`:
    - `SELECT, INSERT, UPDATE, DELETE` on all tables except `audit_log`;
    - `SELECT, INSERT` only on `audit_log`.
  - Helper `openflow.models.base.rls_sql(table: str) -> list[str]` returns the
    ENABLE/FORCE/policy statements, so later migrations reuse it.
    `orgs` gets a custom policy on `id`.

- [ ] **Step 1: Write failing tests in `test_rls.py`.**
  - Use a fixture that seeds orgs A and B, each with one row in every
    org-scoped table, inserted through the owner engine with `app.org_id` set
    per org.
  - Use the helper
    `org_scoped_tables(owner_conn) -> list[str] = SELECT relname FROM pg_class WHERE relrowsecurity AND relforcerowsecurity AND relnamespace='public'::regnamespace`.

```python
async def test_every_table_has_forced_rls(owner_conn):
    tables = await all_public_tables(owner_conn)          # excludes alembic_version
    assert set(tables) == set(await org_scoped_tables(owner_conn))

@pytest.mark.parametrize("table", ORG_SCOPED_TABLES)    # resolved at collection from a static list asserted equal to the DB in the test above
async def test_org_a_cannot_read_org_b(app_conn, two_orgs, table):
    await app_conn.execute(text("SELECT set_config('app.org_id', :o, true)"), {"o": str(two_orgs.a)})
    rows = (await app_conn.execute(text(f"SELECT org_id FROM {table}"))).scalars().all()   # table name from fixed allowlist, not input
    assert rows and all(r == two_orgs.a for r in rows)

async def test_insert_into_other_org_rejected(app_conn, two_orgs):  # WITH CHECK
    ...set context A, INSERT INTO roles(org_id, key, name) VALUES (B, 'x', 'x')
    with pytest.raises(DBAPIError, match="row-level security"): ...

async def test_update_other_org_affects_zero_rows(app_conn, two_orgs): ...  # rowcount == 0

async def test_no_context_sees_nothing(app_conn, two_orgs):
    assert (await app_conn.execute(text("SELECT count(*) FROM users"))).scalar() == 0

async def test_app_role_cannot_bypass_rls(app_conn):
    assert (await app_conn.execute(text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user"))).scalar() is False

async def test_audit_log_is_append_only(app_conn, two_orgs):
    with pytest.raises(DBAPIError, match="permission denied"):
        ...UPDATE audit_log SET action='x'

async def test_auth_find_user_works_without_context(app_conn, two_orgs):
    row = (await app_conn.execute(text("SELECT * FROM auth_find_user('A-OWNER@example.com')"))).one()
    assert row.org_id == two_orgs.a
```

- [ ] **Step 2: Run them and confirm they fail.** `uv run pytest tests/test_rls.py -v`.
  Expected: FAIL (tables missing).
- [ ] **Step 3: Implement the models and migration `0001_foundation`.** It
  contains the tables, indexes, `CHECK (scope IN ('all','assigned','own'))`,
  RLS via `rls_sql`, grants and the two functions.
  - `users.email` is `citext UNIQUE`.
  - `sessions.expires_at` is indexed.
  - `downgrade()` drops everything it created.
- [ ] **Step 4: Run the tests and confirm they pass.** Run the same command,
  then check the downgrade: `uv run alembic downgrade base && uv run alembic upgrade head`
  (against the test DB). Expected: PASS, no errors.
- [ ] **Step 5: Enable the `migrate` process** in process-compose.
- [ ] **Step 6: Commit:** `feat(db): add foundation schema with forced rls and auth functions`.

### Task 4: Permission registry, `require()`, route-coverage test

**Files:**
- Create: `server/openflow/core/permissions.py`, `server/openflow/core/authz.py`, `server/tests/test_permissions.py`, `server/tests/test_route_coverage.py`

**Interfaces:**
- Consumes:
  - `get_session` and `set_org_context` (Task 2);
  - the `auth_resolve_session` SQL function (Task 3);
  - `SESSION_COOKIE = "openflow_session"`, defined in `core/security.py`,
    which this task creates with only the constant and
    `hash_token(token: str) -> bytes` (SHA-256).
- Produces:
  - `Scope = Literal["all","assigned","own"]`.
  - `@dataclass(frozen=True) Permission(key: str, area: str, label: str, description: str, depends_on: tuple[str, ...] = ())`.
  - `REGISTRY: dict[str, Permission]`, holding exactly the catalog in the
    blueprint's permission table plus `template.manage`. The areas are Jobs,
    Candidates, Applications, Evaluations, Communication, Documents, Process
    setup, Reports and Administration. Dependencies:
    - every `x.<verb>` other than `x.view` → `x.view`;
    - `candidate.view_sensitive` → `candidate.view`;
    - `application.*` → `application.view`;
    - `evaluation.view_others` → `evaluation.view_own`.
  - `expand_dependencies(keys: Iterable[str]) -> set[str]`.
  - `@dataclass(frozen=True) Principal(user_id: UUID, org_id: UUID, role_keys: frozenset[str], grants: Mapping[str, Scope])` with `has(key) -> bool` and `scope(key) -> Scope | None`.
    When several roles grant the same key, the widest scope wins
    (`all > assigned > own`).
  - `get_principal(request, session) -> Principal`, a dependency:
    1. read the cookie, hash it and call `auth_resolve_session`;
    2. if nothing comes back, raise `Unauthorized("not_authenticated")`;
    3. call `set_org_context`;
    4. load the grants and touch `last_seen_at`.
  - `require(key: str) -> Callable[..., Awaitable[Principal]]`, a dependency
    factory. It asserts `key in REGISTRY` at import time, and raises
    `Forbidden("missing_permission", details={"permission": key})`.
    The returned callable carries the attribute `__openflow_permission__ = key`.
  - `public_route()`: a dependency whose callable carries
    `__openflow_public__ = True`.

- [ ] **Step 1: Write failing tests.**

```python
def test_registry_dependencies_exist():
    for permission in REGISTRY.values():
        assert set(permission.depends_on) <= REGISTRY.keys()

def test_registry_has_blueprint_catalog():
    assert {"application.move", "application.override_gate", "evaluation.view_others",
            "template.manage", "role.manage", "audit_log.view"} <= REGISTRY.keys()
    assert len(REGISTRY) == 51   # blueprint table: Jobs 7, Candidates 8, Applications 7, Evaluations 4,
                                 # Communication 3, Documents 5, Process setup 7 (incl. template.manage), Reports 2, Administration 8

def test_expand_dependencies():
    assert expand_dependencies({"application.move"}) == {"application.move", "application.view"}

def test_widest_scope_wins(): ...  # grants own + all for same key → "all"

def test_every_route_declares_permission_or_public():
    app = create_app(test_settings())
    missing = [route.path for route in app.routes if isinstance(route, APIRoute)
               and not route_has_marker(route)]   # walks route.dependant recursively for the marker attributes
    assert missing == []

async def test_protected_route_without_session_401(client):
    response = await client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"
```

(`/api/auth/me` comes in Task 6. Mark that test `xfail(strict=True)` until
Task 6 removes the marker.)

- [ ] **Step 2: Run them and confirm they fail.**
  `uv run pytest tests/test_permissions.py tests/test_route_coverage.py -v`.
  Expected: FAIL.
- [ ] **Step 3: Implement** `permissions.py` and `authz.py`, and attach
  `public_route()` to `/api/health`.
- [ ] **Step 4: Run the tests and confirm they pass.** Expected: PASS, except
  the strict xfail.
- [ ] **Step 5: Commit:** `feat(authz): add permission registry, require() and route coverage test`.

### Task 5: Orgs, preset roles, audit, CLI `create-org`

**Files:**
- Create: `server/openflow/core/audit.py`, `server/openflow/repositories/{orgs,users,roles,audit}.py`, `server/openflow/services/{orgs,roles}.py`, `server/openflow/cli.py`, `server/tests/test_orgs.py`, `server/tests/test_role_invariants.py`
- Modify: `server/pyproject.toml` (add `[project.scripts] openflow = "openflow.cli:app"`)

**Interfaces:**
- Consumes: `REGISTRY` and `expand_dependencies` (Task 4).
- Produces:
  - `core.audit.record(session, *, org_id: UUID, actor_id: UUID | None, action: str, entity_type: str, entity_id: UUID | None, data: dict | None = None) -> None`.
  - `services.roles.PRESET_ROLES: dict[str, PresetRole]`. Keys: `owner`,
    `hr_admin`, `recruiter`, `hiring_manager`, `evaluator`, `viewer`.
    `PresetRole(name: str, grants: dict[str, Scope], locked: bool)`. Grants
    per the blueprint preset table and the spec's "Resolved details":
    - **owner:** every key, all.
    - **hr_admin:** everything except `org.settings` and `backup.run`, all.
    - **recruiter:**
      - all of Jobs, Candidates (incl. `view_sensitive`) and Applications
        except `override_gate`;
      - Communication, Documents and Reports;
      - `evaluation.view_own`/`view_others`;
      - scope all.
    - **hiring_manager:**
      - `job.view`, `candidate.view`, `application.view`/`move`/`reject`;
      - `evaluation.submit`/`view_own`/`view_others`;
      - `document.view`, `report.view`;
      - scope assigned.
    - **evaluator:**
      - `job.view`, `candidate.view`, `application.view`: assigned;
      - `evaluation.submit`: assigned;
      - `evaluation.view_own`: own.
    - **viewer:** every `*.view*` key incl. `audit_log.view`, `report.view`,
      `pipeline.view`; all.
  - `services.orgs.create_org(session, *, name: str, slug: str, owner_email: str, owner_password: str, owner_display_name: str) -> CreatedOrg(org_id, owner_user_id)`.
    In one transaction it:
    1. generates the org id and sets the context;
    2. inserts the org;
    3. creates the preset roles (dependencies expanded);
    4. creates the owner user with the argon2id hash
       (`core.security.hash_password`, added here);
    5. assigns the owner role and writes the audit row.
    A duplicate slug or email raises `Conflict`.
  - `services.roles.assert_owner_invariant(session, org_id)` raises
    `Conflict("last_owner")` if no active user holds `owner`.
  - `services.roles.assert_not_removing_own_role_manage(session, actor_id, new_role_keys)`
    raises `Conflict("self_lockout")`.
  - CLI: `openflow create-org --name --slug --owner-email [--owner-name]`. It
    prompts for the password twice (hidden) and runs as `MIGRATION_DATABASE_URL`.

- [ ] **Step 1: Write failing tests.**

```python
async def test_create_org_seeds_six_presets(owner_session):
    created = await create_org(owner_session, name="Org A", slug="org-a", owner_email="a@x.test",
                               owner_password="correct horse", owner_display_name="A")
    keys = await role_keys(owner_session, created.org_id)
    assert keys == {"owner", "hr_admin", "recruiter", "hiring_manager", "evaluator", "viewer"}

async def test_owner_role_locked_and_has_every_permission(...): ...
async def test_evaluator_grants_match_spec(...):
    assert grants == {"job.view": "assigned", "candidate.view": "assigned", "application.view": "assigned",
                      "evaluation.submit": "assigned", "evaluation.view_own": "own"}
async def test_preset_grants_include_dependencies(...): ...   # every granted key's depends_on also granted
async def test_create_org_writes_audit_row(...): ...
async def test_create_org_duplicate_is_atomic(owner_session):  # Review Focus
    ...second create with same slug raises Conflict; count of orgs and users unchanged
async def test_last_owner_cannot_be_removed(...): ...          # Conflict("last_owner")
async def test_cannot_remove_own_role_manage(...): ...         # Conflict("self_lockout")
def test_cli_create_org(tmp_db, cli_runner): ...                # typer CliRunner with input="pw\npw\n", exit_code 0
```

- [ ] **Step 2: Run them and confirm they fail.**
  `uv run pytest tests/test_orgs.py tests/test_role_invariants.py -v`.
  Expected: FAIL.
- [ ] **Step 3: Implement** the audit module, repositories, the services, and
  `hash_password`/`verify_password` in `core/security.py` (argon2-cffi
  `PasswordHasher()` defaults), plus the CLI.
- [ ] **Step 4: Run the tests and confirm they pass.** Expected: PASS.
- [ ] **Step 5: Commit:** `feat(orgs): add org creation with preset roles, audit and cli`.

### Task 6: Auth: login, logout, me, CSRF, rate limit

**Files:**
- Create: `server/openflow/repositories/sessions.py`, `server/openflow/services/auth.py`, `server/openflow/schemas/auth.py`, `server/openflow/api/routers/{auth,roles}.py`, `server/openflow/core/{csrf,rate_limit}.py`, `server/tests/test_auth.py`, `server/tests/test_csrf.py`

**Interfaces:**
- Consumes:
  - `get_principal`, `require` and `public_route` (Task 4);
  - `verify_password` and `hash_token` (Tasks 4–5);
  - `audit.record`.
- Produces:
  - `POST /api/auth/login` (public). Body `{email, password}`. On success,
    200 with a `MeResponse` and the cookie set. Errors:
    - any bad credentials → 401 `invalid_credentials`, identical for unknown
      email, wrong password and inactive user;
    - rate-limited → 429 `too_many_attempts`.
  - `POST /api/auth/logout` (public; no-op without a cookie) → 204. It deletes
    the session row and clears the cookie.
  - `GET /api/auth/me` (`require`s an authenticated principal). Add the
    registry pseudo-check `authenticated()`: a dependency carrying
    `__openflow_permission__ = "authenticated"`, which the coverage test
    accepts. Returns
    `MeResponse{user:{id,email,display_name}, org:{id,name,slug}, roles:[key], permissions:{key: scope}}`.
  - `GET /api/roles` (`role.manage`) → the roles with their grants.
  - `GET /api/permissions` (`role.manage`) → the registry catalog grouped by
    area.
  - `core.csrf.OriginCheckMiddleware`: for non-GET/HEAD/OPTIONS requests that
    carry the session cookie, a missing `Origin` or one not in
    `ALLOWED_ORIGINS` returns 403 `bad_origin`.
  - `core.rate_limit.LoginRateLimiter(max_attempts=5, window_seconds=300)`:
    in-memory sliding window keyed by `email.lower()` and by client IP. Only
    failed attempts count; a success resets the key.

- [ ] **Step 1: Write failing tests.**

```python
async def test_login_sets_cookie_and_me_works(client, org_a): ...      # cookie HttpOnly, SameSite=lax; /me 200 with roles ["owner"]
async def test_login_email_case_insensitive(client, org_a): ...         # "  A@X.TEST " logs in
async def test_bad_password_and_unknown_email_same_response(client, org_a): ...
async def test_inactive_user_cannot_login(client, org_a): ...
async def test_expired_session_rejected(client, org_a, owner_session): ...   # set expires_at in past → 401
async def test_logout_revokes_session(client, org_a): ...               # old cookie → 401
async def test_session_token_stored_hashed(client, org_a, owner_session): ...  # raw cookie value not in sessions.token_hash; sha256 matches
async def test_rate_limit_after_five_failures(client, org_a): ...       # 6th → 429
async def test_me_permissions_include_scopes(client, evaluator_a): ...  # {"application.view": "assigned", ...}
async def test_roles_endpoint_requires_role_manage(client, evaluator_a): ...  # 403 missing_permission
async def test_post_without_origin_rejected_when_cookie(client_no_origin, logged_in): ...  # 403 bad_origin
async def test_post_with_foreign_origin_rejected(...): ...
async def test_login_without_cookie_needs_no_origin(...): ...           # login itself works without Origin (no cookie yet)
async def test_org_a_user_cannot_see_org_b_roles(client, org_a, org_b): ...   # /api/roles lists only A's roles
```

Remove the strict xfail from `test_protected_route_without_session_401`.

- [ ] **Step 2: Run them and confirm they fail.**
  `uv run pytest tests/test_auth.py tests/test_csrf.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the services, routes, middleware and limiter.
  - Login calls `auth_find_user`. On success it runs `set_org_context` and
    inserts the session with `expires_at = now() + SESSION_TTL_HOURS`.
  - Run argon2 verification with `run_in_threadpool`.
  - For an unknown email, still verify against a dummy hash, so the timing is
    uniform.
  - Write an audit entry for `auth.login` (success only) and `auth.logout`.
- [ ] **Step 4: Run the full suite and confirm it passes.**
  `uv run pytest -q && uv run ruff check . && uv run pyright`. Expected: all
  pass, 0 errors.
- [ ] **Step 5: Commit:** `feat(auth): add cookie session login, logout, me, origin check and rate limit`.

### Task 7: Frontend: scaffold, apiClient, login, authenticated shell

**Files:**
- Create: `web/` (Vite react-ts template), `web/src/lib/{apiClient,queryClient}.ts`, `web/src/features/auth/{LoginPage.tsx,useMe.ts,RequireAuth.tsx}`, `web/src/routes/{router.tsx,AppShell.tsx}`, `web/src/lib/apiClient.test.ts`, `web/src/features/auth/LoginPage.test.tsx`, `web/vite.config.ts` (proxy `/api` → `http://127.0.0.1:8000`), `web/eslint.config.js`, `.editorconfig` (indent 4)

**Interfaces:**
- Consumes: `/api/auth/login`, `/api/auth/logout` and `/api/auth/me` (Task 6).
- Produces:
  - `apiClient.request<T>(method, path, body?) -> Promise<T>` (plus `get`,
    `post`, `put`, `patch` and `del` helpers). It sends
    `credentials: 'include'` and JSON.
  - Non-2xx responses throw `ApiError{status, code, message, details}`, parsed
    from the error shape. Anything else becomes code `network_error` or
    `unknown_error`.
  - `useMe()`: a TanStack Query hook with key `['me']`; a 401 means `null`.
  - `<RequireAuth>` redirects to `/login?next=`.
  - Routes: `/login` and `/` (shell: user, org, roles, logout). Later phases
    add children under the shell.

- [ ] **Step 1: Scaffold.** Run `npm create vite@latest web -- --template react-ts`.
  Then add tailwind (`@tailwindcss/vite`), react-router,
  `@tanstack/react-query`, react-hook-form, zod, `@hookform/resolvers`,
  vitest, `@testing-library/react`, `@testing-library/user-event` and jsdom.
  Set TS `strict`, and configure prettier/eslint for 4-space indent.
- [ ] **Step 2: Write failing tests.**

```ts
it("throws ApiError with server error shape", async () => {
    mockFetch(422, { error: { code: "gate_failed", message: "Gate failed", details: { reasons: ["x"] } } });
    await expect(apiClient.post("/api/x", {})).rejects.toMatchObject({ status: 422, code: "gate_failed" });
});
it("sends credentials include", ...);
it("LoginPage shows invalid credentials message", ...);   // 401 invalid_credentials → "Wrong email or password."
it("LoginPage validates email format before submit", ...);
```

- [ ] **Step 3: Run them and confirm they fail.** `cd web && npx vitest run`.
  Expected: FAIL.
- [ ] **Step 4: Implement** the client, login page (React Hook Form + Zod) and
  shell. Every query renders loading, error and empty states.
- [ ] **Step 5: Run the checks and confirm they pass.**
  `npx vitest run && npx tsc --noEmit && npx eslint .`. Expected: pass.
- [ ] **Step 6: Enable the `web` process.** Turn it on in process-compose. Then
  in `server/`, run `openflow create-org --name Demo --slug demo --owner-email owner@demo.test`.
  Log in at `http://localhost:5173` and take a screenshot of the shell for the
  PR.
- [ ] **Step 7: Commit:** `feat(web): add react shell with login and api client`.

### Task 8: Packaging: SPA serving, server package, image, compose, flake checks

**Files:**
- Create: `server/openflow/core/spa.py`, `server/tests/test_spa.py`, `deploy/compose.yaml`, `deploy/.env.example`, `deploy/entrypoint.sh`
- Modify: `flake.nix` (add `packages.server`, `packages.serverImage` and
  `checks`), `server/openflow/main.py` (mount the SPA when `WEB_DIST_DIR` is
  set)

**Interfaces:**
- Produces:
  - `mount_spa(app: FastAPI, dist_dir: Path) -> None`. It serves files under
    `dist_dir` via a resolved-path check: `candidate.resolve()` must be inside
    `dist_dir.resolve()`. Any non-`/api` path that isn't a file gets
    `index.html`. `/api/*` paths never fall back.
  - `nix build .#server`: a uv2nix venv, plus `alembic/`, `alembic.ini` and
    the built `web/dist` (from a `buildNpmPackage` sub-derivation) at
    `$out/share/openflow/web`.
  - `nix build .#serverImage`: `dockerTools.buildLayeredImage`, image name
    `openflow`, tag = version.
    - `Cmd = [ entrypoint ]`. The entrypoint runs `alembic upgrade head` with
      `MIGRATION_DATABASE_URL`, then execs
      `uvicorn openflow.main:app --host 0.0.0.0 --port 8080`.
    - `Env WEB_DIST_DIR=…/web`. Expose 8080.
  - `checks.x86_64-linux`: `ruff`, `pyright`, `pytest` (starts a throwaway
    `postgresql_18` in `$TMPDIR` and runs `bootstrap.sql`), `web-lint`
    (eslint + tsc), `web-test` (vitest).
  - `deploy/compose.yaml`:
    - service `db` (`postgres:18`, volume `openflow-db`,
      `./bootstrap.sql` mounted into `/docker-entrypoint-initdb.d/`, a
      healthcheck);
    - service `server` (`image: openflow:<version>`, `env_file: .env`,
      `depends_on: db healthy`, port `8080:8080`, healthcheck
      `GET /api/health`).
    - `deploy/.env.example` lists every env var with placeholder secrets.
  - `bootstrap.sql` reads passwords from `psql -v` variables, so the compose
    init and the dev shell share it. The compose init wraps it in a small
    `00-bootstrap.sh` that passes the env passwords.

- [ ] **Step 1: Write failing tests.**

```python
def test_spa_fallback_and_traversal(tmp_path):    # Review Focus
    (tmp_path / "index.html").write_text("<html>app</html>")
    (tmp_path / "assets").mkdir(); (tmp_path / "assets/app.js").write_text("js")
    client = TestClient(app_with_spa(tmp_path))
    assert client.get("/jobs/123").text == "<html>app</html>"
    assert client.get("/assets/app.js").text == "js"
    (tmp_path.parent / "secret.txt").write_text("secret")
    for path in ("/../secret.txt", "/assets/%2e%2e/%2e%2e/secret.txt", "/%2e%2e/secret.txt"):
        response = client.get(path)
        assert "secret" not in response.text          # never escapes dist; index fallback or 404 both fine
    api_response = client.get("/api/does-not-exist")
    assert api_response.status_code == 404
    assert api_response.json()["error"]["code"] == "not_found"
```

- [ ] **Step 2: Run them and confirm they fail.** `uv run pytest tests/test_spa.py -v`.
  Expected: FAIL.
- [ ] **Step 3: Implement** `spa.py` and wire it into `main.create_app`.
- [ ] **Step 4: Run the tests and confirm they pass.** Expected: PASS.
- [ ] **Step 5: Add the flake outputs.** Add `packages.server`,
  `packages.serverImage` and `checks`, following the current uv2nix README;
  psycopg's binary or C extension may need a build-system override.
  **If uv2nix can't build the venv after a reasonable attempt, stop and ask the
  user before using any Dockerfile** (spec: "needs your OK").
- [ ] **Step 6: Run the checks and build the image.**
  `nix flake check -L 2>&1 | tail -n 30 && nix build .#serverImage`.
  Expected: all checks pass, and `result` is an image tarball.
- [ ] **Step 7: Run the image with Compose.**
  `docker load < result && cd deploy && cp .env.example .env && docker compose up -d && sleep 15 && curl -s localhost:8080/api/health`
  → `{"status":"ok","database":"ok"}`. If the docker CLI in the container
  can't reach a daemon, retry via `distrobox-host-exec`.
  - Then run
    `docker compose exec server openflow create-org --name Demo --slug demo --owner-email owner@demo.test`.
  - Log in at `http://localhost:8080` and take a screenshot.
  - Finally, `docker compose down -v`.
- [ ] **Step 8: Commit:** `build: add nix server package, single image and compose deployment`.

### Task 9: Decisions, retro, review, PR

**Files:**
- Create: `docs/decisions/0001-cookie-sessions.md`, `0002-async-sqlalchemy.md`, `0003-uuidv7-keys.md`, `0004-forced-rls-two-roles.md`, `0005-single-server-image.md`, `docs/decisions/phase-1-retro.md`

- [ ] **Step 1: Write the ADRs.** Five short ADRs (Context / Decision /
  Alternatives / Consequences), copying the rationale from the spec's
  approaches table. Add a retro note covering what worked, what surprised us,
  and the LLM errors caught.
- [ ] **Step 2: Run the full verification.**
  `nix flake check` plus `cd server && uv run pytest -q`. Paste the results
  into the PR description.
- [ ] **Step 3: Run the `spec-reviewer` subagent.** Give it the branch diff
  against `main`, this plan and the spec's Phase 1 section. Fix the blocking
  gaps.
- [ ] **Step 4: Commit** (`docs: add phase 1 decisions and retro`). **Ask the
  user before pushing.** After the push, open the PR with
  `gh pr create --body-file`, then post the inline review comments (CLAUDE.md:
  more than 100 changed lines).
