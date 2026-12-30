"""Shared test fixtures: test DB engines, settings, HTTP client and per-test cleanup."""

import asyncio
import importlib.util
import json
import os
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from alembic import command
from openflow.core.config import Settings
from openflow.core.db import engine_for, session_factory_for, set_org_context
from openflow.core.logging import configure_logging
from openflow.core.mfa_secrets import matched_time_step, new_encryption_key
from openflow.core.rate_limit import LoginRateLimiter
from openflow.core.security import hash_password
from openflow.main import create_app
from openflow.repositories import roles as roles_repository
from openflow.repositories import users as users_repository
from openflow.services import mfa as mfa_service
from openflow.services import mfa_account
from openflow.services.orgs import create_org
from tests.email.mailpit import MailpitServer, start_mailpit

# Settings requires a storage directory; set before anything builds Settings or spawns a process.
os.environ.setdefault("FILE_STORAGE_DIR", tempfile.mkdtemp(prefix="openflow-test-files-"))
TEST_DATABASE_NAME = "openflow_test"
# Tables whose rows are immutable (guarded by row and TRUNCATE triggers).
IMMUTABLE_TABLES = ("pipeline_versions", "form_definitions", "message_templates")
TEST_PASSWORD = "correct horse"
# The origin every test client uses; a local one, so MFA_REQUIRED=false is allowed.
TEST_ORIGIN = "http://localhost"
# The server's clock for matching codes; tests take codes for explicit offsets from it, so
# no test depends on when a 30 second step ends.
FIXED_NOW = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
SERVER_DIR = Path(__file__).resolve().parent.parent

# Lists every table with row level security enabled (org-scoped tables and orgs).
RLS_TABLES_QUERY = """
    SELECT format('%I.%I', namespace.nspname, class.relname)
    FROM pg_class AS class
    JOIN pg_namespace AS namespace ON namespace.oid = class.relnamespace
    WHERE class.relkind = 'r' AND class.relrowsecurity AND namespace.nspname = 'public'
"""


def load_migration(filename: str) -> ModuleType:
    """Import a migration module by file name (it is not a valid identifier)."""
    path = SERVER_DIR / "alembic" / "versions" / filename
    spec = importlib.util.spec_from_file_location(f"migration_{path.stem}", path)
    # Fail closed: a missing migration file must not pass silently.
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require_test_database(url: str) -> str:
    """Return the URL, aborting the whole run unless it points at openflow_test."""
    database_name = make_url(url).database
    # Guard: never touch a database other than the dedicated test one.
    if database_name != TEST_DATABASE_NAME:
        pytest.exit(
            f"Refusing to run: database is {database_name!r}, expected {TEST_DATABASE_NAME!r}",
            returncode=2,
        )
    return url


def required_env(name: str) -> str:
    """Read a mandatory environment variable or abort the run."""
    value = os.environ.get(name)
    # A missing variable means the dev shell is not active.
    if not value:
        pytest.exit(f"Missing environment variable {name}; run inside `nix develop`", returncode=2)
    return value


@pytest.fixture(scope="session")
def test_settings() -> Settings:
    """Settings pointing at the test database with test-friendly cookie and origin rules."""
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=require_test_database(required_env("TEST_DATABASE_URL")),
        migration_database_url=require_test_database(required_env("TEST_MIGRATION_DATABASE_URL")),
        allowed_origins=[TEST_ORIGIN],
        mfa_required=False,
        mfa_encryption_keys=new_encryption_key(),  # pyright: ignore[reportArgumentType]
        cookie_secure=False,
        expose_internal_origin=True,
        file_storage_dir=Path(required_env("FILE_STORAGE_DIR")),
    )


@pytest_asyncio.fixture(scope="session")
async def owner_engine(test_settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Engine connecting as the table owner (bypasses nothing it must not; used for setup)."""
    engine = engine_for(test_settings.migration_database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(scope="session")
async def app_engine(test_settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Engine connecting as the unprivileged application role (subject to RLS)."""
    engine = engine_for(test_settings.database_url)
    yield engine
    await engine.dispose()


def upgrade_to_head(owner_url: str) -> None:
    """Run `alembic upgrade head` against the given (already guarded) owner URL."""
    config = Config(str(SERVER_DIR / "alembic.ini"))
    config.attributes["migration_url"] = owner_url
    command.upgrade(config, "head")


@pytest_asyncio.fixture(scope="session")
async def migrated_db(test_settings: Settings) -> None:
    """Bring openflow_test to the latest schema once per run (guarded by the DB-name check)."""
    owner_url = require_test_database(test_settings.migration_database_url)
    # Alembic's env.py calls asyncio.run, so it must run in a thread without a running loop.
    await asyncio.to_thread(upgrade_to_head, owner_url)


@pytest_asyncio.fixture(autouse=True)
async def truncate_org_scoped_tables(owner_engine: AsyncEngine, migrated_db: None) -> None:
    """Empty every RLS table before each test (alembic_version is not an RLS table)."""
    async with owner_engine.begin() as connection:
        result = await connection.execute(text(RLS_TABLES_QUERY))
        table_names = [row[0] for row in result]
        # Defensive: a migrated schema always has RLS tables.
        if not table_names:
            return
        # The immutable tables block TRUNCATE for every role; lift that for this cleanup only.
        for table in IMMUTABLE_TABLES:
            await connection.execute(
                text(f"ALTER TABLE {table} DISABLE TRIGGER {table}_no_truncate")
            )
        # Table names come from pg_class (quoted by format %I), never from user input.
        await connection.execute(text(f"TRUNCATE {', '.join(table_names)} CASCADE"))
        # Re-arm the triggers inside the same transaction.
        for table in IMMUTABLE_TABLES:
            await connection.execute(
                text(f"ALTER TABLE {table} ENABLE TRIGGER {table}_no_truncate")
            )


@pytest_asyncio.fixture
async def client(test_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """HTTP client bound directly to the ASGI app, sending a same-origin Origin header."""
    app = create_app(test_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url=TEST_ORIGIN,
        headers={"Origin": TEST_ORIGIN},
    ) as http_client:
        yield http_client
    await app.state.engine.dispose()


@pytest_asyncio.fixture
async def owner_session(owner_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """Session as the owner role; the open transaction is rolled back after the test."""
    async with session_factory_for(owner_engine)() as session:
        yield session
        await session.rollback()


@pytest.fixture(autouse=True)
def restore_logging() -> Iterator[None]:
    """Point structlog back at stdout after a CLI run configured it for the runner's stderr."""
    yield
    configure_logging("INFO")


@pytest.fixture
def cli_database_env(monkeypatch: pytest.MonkeyPatch, test_settings: Settings) -> None:
    """Point the CLI at the guarded test owner database via MIGRATION_DATABASE_URL."""
    # The caller's DEMO_PASSWORD must not change seed-demo's default behaviour
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    monkeypatch.setenv(
        "MIGRATION_DATABASE_URL", require_test_database(test_settings.migration_database_url)
    )


@pytest_asyncio.fixture
async def client_no_origin(test_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """HTTP client that sends no Origin header (like a non-browser caller)."""
    app = create_app(test_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=TEST_ORIGIN) as http_client:
        yield http_client
    await app.state.engine.dispose()


@dataclass(frozen=True)
class SeededUser:
    """A committed user: ids plus the plaintext login credentials."""

    org_id: UUID
    user_id: UUID
    username: str
    password: str = TEST_PASSWORD


async def seed_org(
    owner_engine: AsyncEngine, *, slug: str, username: str, answered: bool = True
) -> SeededUser:
    """Create and commit an org with preset roles and an owner.

    Unless answered is False, the owner is past the question of the first sign-in.
    """
    async with session_factory_for(owner_engine)() as session, session.begin():
        created = await create_org(
            session,
            name=slug,
            slug=slug,
            owner_username=username,
            owner_password=TEST_PASSWORD,
            owner_display_name="Owner",
        )
        if answered:
            await users_repository.set_mfa_policy(session, created.owner_user_id, "roles")
    return SeededUser(created.org_id, created.owner_user_id, username)


@cache
def cached_test_password_hash() -> str:
    """Hash the shared test password once per run (argon2 is slow by design)."""
    return hash_password(TEST_PASSWORD)


async def seed_user_with_role(
    owner_engine: AsyncEngine, *, org_id: UUID, username: str, role_key: str
) -> SeededUser:
    """Add an active user holding exactly one preset role to an existing org."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_id)
        user_id = await users_repository.insert_user(
            session,
            org_id=org_id,
            username=username,
            display_name="Seeded",
            password_hash=cached_test_password_hash(),
        )
        role_id = (
            await session.execute(
                text("SELECT id FROM roles WHERE org_id = :org_id AND key = :key"),
                {"org_id": org_id, "key": role_key},
            )
        ).scalar_one()
        await roles_repository.assign_role(session, org_id=org_id, user_id=user_id, role_id=role_id)
    return SeededUser(org_id, user_id, username)


@pytest_asyncio.fixture
async def org_a(owner_engine: AsyncEngine) -> SeededUser:
    """Committed org A with its owner."""
    return await seed_org(owner_engine, slug="org-a", username="a@x.test")


@pytest_asyncio.fixture
async def org_b(owner_engine: AsyncEngine) -> SeededUser:
    """Committed org B with its owner (distinct username and slug)."""
    return await seed_org(owner_engine, slug="org-b", username="b@x.test")


@pytest_asyncio.fixture
async def evaluator_a(owner_engine: AsyncEngine, org_a: SeededUser) -> SeededUser:
    """A user of org A who holds only the evaluator preset role."""
    return await seed_user_with_role(
        owner_engine, org_id=org_a.org_id, username="eval@x.test", role_key="evaluator"
    )


@asynccontextmanager
async def client_with(
    settings: Settings, limiter: LoginRateLimiter | None = None
) -> AsyncIterator[httpx.AsyncClient]:
    """A same-origin client on a fresh app built from the settings.

    A limiter replaces the app's own, so that a test can move its clock.
    """
    app = create_app(settings)
    if limiter is not None:
        app.state.login_rate_limiter = limiter
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=TEST_ORIGIN,
        headers={"Origin": TEST_ORIGIN},
    ) as http_client:
        yield http_client
    await app.state.engine.dispose()


@pytest.fixture
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the service match codes against FIXED_NOW instead of the wall clock."""
    # Both services match codes: one at sign-in, one on the account page.
    for module in (mfa_service, mfa_account):
        monkeypatch.setattr(
            module,
            "matched_time_step",
            lambda secret, code: matched_time_step(secret, code, at=FIXED_NOW),
        )


@pytest.fixture
def mfa_settings(test_settings: Settings) -> Settings:
    """The test settings with the second factor required."""
    return test_settings.model_copy(update={"mfa_required": True})


@pytest_asyncio.fixture
async def hr_admin_a(owner_engine: AsyncEngine, org_a: SeededUser) -> SeededUser:
    """A second privileged user of org A."""
    return await seed_user_with_role(
        owner_engine, org_id=org_a.org_id, username="hr@x.test", role_key="hr_admin"
    )


@pytest_asyncio.fixture
async def clients(mfa_settings: Settings, frozen_clock: None) -> Any:
    """A factory for independent browsers (own cookies), closed together at the end."""
    async with AsyncExitStack() as stack:

        async def new_client() -> httpx.AsyncClient:
            """Open one more browser on its own app instance."""
            return await stack.enter_async_context(client_with(mfa_settings))

        yield new_client


# Preset roles in blueprint order; the owner is the org's own seeded user.
PRESET_ROLE_KEYS = ("owner", "hr_admin", "recruiter", "hiring_manager", "evaluator", "viewer")
OrgUsers = dict[tuple[str, str], SeededUser]


@pytest_asyncio.fixture
async def org_users(owner_engine: AsyncEngine, org_a: SeededUser, org_b: SeededUser) -> OrgUsers:
    """One user per preset role in each org, keyed (org letter, role key); owners are the orgs."""
    users: OrgUsers = {("a", "owner"): org_a, ("b", "owner"): org_b}
    # Every non-owner preset role gets its own user in both orgs.
    for letter, org in (("a", org_a), ("b", org_b)):
        for role_key in PRESET_ROLE_KEYS[1:]:
            users[(letter, role_key)] = await seed_user_with_role(
                owner_engine,
                org_id=org.org_id,
                username=f"{role_key}@{letter}.test",
                role_key=role_key,
            )
    return users


LoginAs = Callable[..., Awaitable[httpx.AsyncClient]]


@pytest_asyncio.fixture
async def login_as(test_settings: Settings, org_users: OrgUsers) -> AsyncIterator[LoginAs]:
    """Factory: `await login_as("recruiter", org="a")` returns a logged-in client (own cookies)."""
    app = create_app(test_settings)
    transport = httpx.ASGITransport(app=app)
    opened: list[httpx.AsyncClient] = []

    async def log_in(role_key: str, org: str = "a") -> httpx.AsyncClient:
        """Open a same-origin client and log the role's user in."""
        user = org_users[(org, role_key)]
        http_client = httpx.AsyncClient(
            transport=transport,
            base_url=TEST_ORIGIN,
            headers={"Origin": TEST_ORIGIN},
        )
        opened.append(http_client)
        response = await http_client.post(
            "/api/auth/login", json={"username": user.username, "password": user.password}
        )
        assert response.status_code == 200, response.text
        return http_client

    yield log_in
    # Close every client, then the app's connection pool.
    for http_client in opened:
        await http_client.aclose()
    await app.state.engine.dispose()


@dataclass(frozen=True)
class SeededJobs:
    """Open jobs of one org, one per seed, with their pinned pipeline version ids."""

    org_id: UUID
    deped_job_id: UUID
    tech_job_id: UUID
    deped_version_id: UUID
    tech_version_id: UUID


async def seed_open_jobs(
    owner_engine: AsyncEngine, org: SeededUser, users: OrgUsers, letter: str
) -> SeededJobs:
    """Insert an open job per seed pipeline; evaluator and hiring manager join the DepEd team."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org.org_id)
        versions = {
            row.name: row.id
            for row in await session.execute(
                text(
                    "SELECT t.name, v.id FROM pipeline_versions v "
                    "JOIN pipeline_templates t ON t.org_id = v.org_id AND t.id = v.template_id"
                )
            )
        }
        job_ids: dict[str, UUID] = {}
        # One open job on each seed's version.
        for title, template_name in (("Teacher I", "DepEd Teacher I"), ("Engineer", "Tech")):
            version_id = next(v for name, v in versions.items() if name.startswith(template_name))
            job_ids[title] = (
                await session.execute(
                    text(
                        "INSERT INTO jobs (org_id, title, status, pipeline_version_id, created_by) "
                        "VALUES (:org_id, :title, 'open', :version_id, :created_by) RETURNING id"
                    ),
                    {
                        "org_id": org.org_id,
                        "title": title,
                        "version_id": version_id,
                        "created_by": org.user_id,
                    },
                )
            ).scalar_one()
        # The DepEd job's team: evaluator and hiring manager only.
        for role_key in ("evaluator", "hiring_manager"):
            await session.execute(
                text("INSERT INTO job_team (org_id, job_id, user_id) VALUES (:o, :j, :u)"),
                {
                    "o": org.org_id,
                    "j": job_ids["Teacher I"],
                    "u": users[(letter, role_key)].user_id,
                },
            )
        deped_version = next(v for n, v in versions.items() if n.startswith("DepEd"))
        tech_version = next(v for n, v in versions.items() if n.startswith("Tech"))
    return SeededJobs(
        org.org_id, job_ids["Teacher I"], job_ids["Engineer"], deped_version, tech_version
    )


@pytest_asyncio.fixture
async def jobs_a(owner_engine: AsyncEngine, org_a: SeededUser, org_users: OrgUsers) -> SeededJobs:
    """Open DepEd and Tech jobs in org A."""
    return await seed_open_jobs(owner_engine, org_a, org_users, "a")


@pytest_asyncio.fixture
async def jobs_b(owner_engine: AsyncEngine, org_b: SeededUser, org_users: OrgUsers) -> SeededJobs:
    """Open DepEd and Tech jobs in org B."""
    return await seed_open_jobs(owner_engine, org_b, org_users, "b")


async def seed_application(
    owner_engine: AsyncEngine,
    jobs: SeededJobs,
    stage: str,
    *,
    tech: bool = False,
    email: str | None = None,
) -> tuple[UUID, UUID]:
    """Insert a candidate and an application at the stage; return (application id, version id)."""
    job_id = jobs.tech_job_id if tech else jobs.deped_job_id
    version_id = jobs.tech_version_id if tech else jobs.deped_version_id
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, jobs.org_id)
        candidate_id = (
            await session.execute(
                text(
                    "INSERT INTO candidates (org_id, full_name, email) "
                    "VALUES (:o, 'Ann', :e) RETURNING id"
                ),
                {"o": jobs.org_id, "e": email or f"{stage}-{tech}@c.test"},
            )
        ).scalar_one()
        application_id = (
            await session.execute(
                text(
                    "INSERT INTO applications "
                    "(org_id, job_id, candidate_id, pipeline_version_id, current_stage_key) "
                    "VALUES (:o, :j, :c, :v, :s) RETURNING id"
                ),
                {"o": jobs.org_id, "j": job_id, "c": candidate_id, "v": version_id, "s": stage},
            )
        ).scalar_one()
        await session.execute(
            text(
                "INSERT INTO stage_transitions (org_id, application_id, from_stage, to_stage) "
                "VALUES (:o, :a, NULL, 'applied')"
            ),
            {"o": jobs.org_id, "a": application_id},
        )
    return application_id, version_id


async def seed_submission(
    owner_engine: AsyncEngine,
    jobs: SeededJobs,
    users: OrgUsers,
    application_id: UUID,
    *,
    form_key: str,
    stage: str,
    data: dict[str, Any],
) -> None:
    """Insert a form submission straight into the table (bypassing the submissions API)."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, jobs.org_id)
        await session.execute(
            text(
                "INSERT INTO form_submissions "
                "(org_id, application_id, stage_key, form_definition_id, evaluator_id, data) "
                "SELECT :o, :a, :s, f.id, :u, CAST(:d AS jsonb) FROM form_definitions f "
                "WHERE f.key = :k AND f.pipeline_version_id = :v"
            ),
            {
                "o": jobs.org_id,
                "a": application_id,
                "s": stage,
                "u": users[("a", "evaluator")].user_id,
                "d": json.dumps(data),
                "k": form_key,
                "v": jobs.deped_version_id,
            },
        )


# --- shared RLS fixtures (two committed orgs, owner/app connections) ---

SET_CONTEXT_SQL = text("SELECT set_config('app.org_id', :org_id, true)")


@dataclass
class TwoOrgs:
    """Identifiers of the two seeded orgs and their sessions."""

    a: UUID
    b: UUID
    token_hash_a: bytes
    token_hash_b: bytes
    user_b: UUID
    role_b: UUID
    # Org B's engine rows by name: template, version, form, job, candidate, application.
    engine_b: dict[str, UUID]
    user_a: UUID
    engine_a: dict[str, UUID]


async def set_context(connection: AsyncConnection, org_id: UUID) -> None:
    """Bind app.org_id for the current transaction."""
    await connection.execute(SET_CONTEXT_SQL, {"org_id": str(org_id)})


@pytest_asyncio.fixture
async def owner_conn(
    owner_engine: AsyncEngine, migrated_db: None
) -> AsyncIterator[AsyncConnection]:
    """Owner connection inside a transaction that is rolled back at the end."""
    async with owner_engine.connect() as connection:
        transaction = await connection.begin()
        yield connection
        await transaction.rollback()


@pytest_asyncio.fixture
async def app_conn(app_engine: AsyncEngine, migrated_db: None) -> AsyncIterator[AsyncConnection]:
    """App-role connection inside a transaction that is rolled back at the end."""
    async with app_engine.connect() as connection:
        transaction = await connection.begin()
        yield connection
        await transaction.rollback()


async def seed_engine_rows(
    connection: AsyncConnection, params: dict[str, object]
) -> dict[str, UUID]:
    """Insert one row per engine table for the org in `params` (context already set)."""
    ids: dict[str, UUID] = {}
    ids["template"] = (
        await connection.execute(
            text(
                "INSERT INTO pipeline_templates (org_id, kind, name) "
                "VALUES (:org, 'pipeline', 'T') RETURNING id"
            ),
            params,
        )
    ).scalar_one()
    ids["version"] = (
        await connection.execute(
            text(
                "INSERT INTO pipeline_versions (org_id, template_id, version, definition) "
                "VALUES (:org, :template, 1, '{}') RETURNING id"
            ),
            params | ids,
        )
    ).scalar_one()
    ids["form"] = (
        await connection.execute(
            text(
                "INSERT INTO form_definitions "
                "(org_id, pipeline_version_id, key, title, json_schema, ui_schema) "
                "VALUES (:org, :version, 'f', 'F', '{}', '{}') RETURNING id"
            ),
            params | ids,
        )
    ).scalar_one()
    ids["job"] = (
        await connection.execute(
            text(
                "INSERT INTO jobs (org_id, title, pipeline_version_id) "
                "VALUES (:org, 'J', :version) RETURNING id"
            ),
            params | ids,
        )
    ).scalar_one()
    await connection.execute(
        text("INSERT INTO job_team (job_id, user_id, org_id) VALUES (:job, :user, :org)"),
        params | ids,
    )
    ids["candidate"] = (
        await connection.execute(
            text("INSERT INTO candidates (org_id, full_name) VALUES (:org, 'C') RETURNING id"),
            params,
        )
    ).scalar_one()
    ids["application"] = (
        await connection.execute(
            text(
                "INSERT INTO applications "
                "(org_id, job_id, candidate_id, pipeline_version_id, current_stage_key) "
                "VALUES (:org, :job, :candidate, :version, 'applied') RETURNING id"
            ),
            params | ids,
        )
    ).scalar_one()
    await connection.execute(
        text(
            "INSERT INTO stage_transitions (org_id, application_id, to_stage) "
            "VALUES (:org, :application, 'applied')"
        ),
        params | ids,
    )
    await connection.execute(
        text(
            "INSERT INTO form_submissions "
            "(org_id, application_id, stage_key, form_definition_id, evaluator_id, data) "
            "VALUES (:org, :application, 'applied', :form, :user, '{}')"
        ),
        params | ids,
    )
    ids["background_job"] = (
        await connection.execute(
            text(
                "INSERT INTO background_jobs (org_id, kind, idempotency_key, application_id) "
                "VALUES (:org, 'test_noop', 'seed-job', :application) RETURNING id"
            ),
            params | ids,
        )
    ).scalar_one()
    await connection.execute(
        text(
            "INSERT INTO background_job_attempts (org_id, job_id, attempt, outcome) "
            "VALUES (:org, :background_job, 1, 'failed')"
        ),
        params | ids,
    )
    await connection.execute(
        text(
            "INSERT INTO message_templates (org_id, pipeline_version_id, key, kind, content) "
            "VALUES (:org, :version, 'seed', 'email', '{}')"
        ),
        params | ids,
    )
    await connection.execute(
        text(
            "INSERT INTO email_mock_deliveries (org_id, idempotency_key, message_id) "
            "VALUES (:org, 'seed-delivery', 'seed-message')"
        ),
        params,
    )
    ids["document"] = (
        await connection.execute(
            text(
                "INSERT INTO documents (org_id, application_id, template_key, storage_path, "
                "media_type, size, sha256, created_by_job_id) "
                "VALUES (:org, :application, 'seed', 'seed.pdf', 'application/pdf', 1, "
                "repeat('0', 64), :background_job) RETURNING id"
            ),
            params | ids,
        )
    ).scalar_one()
    ids["notification"] = (
        await connection.execute(
            text(
                "INSERT INTO notifications (org_id, user_id, kind, title, body, link, "
                "created_by_job_id) "
                "VALUES (:org, :user, 'stage_entered', 'seed', 'seed', '/jobs', :background_job) "
                "RETURNING id"
            ),
            params | ids,
        )
    ).scalar_one()
    await seed_mfa_rows(connection, params)
    return ids


async def seed_mfa_rows(connection: AsyncConnection, params: dict[str, object]) -> None:
    """Insert one login challenge, MFA credential and recovery code for the seeded user."""
    await connection.execute(
        text(
            "INSERT INTO login_challenges (org_id, user_id, token_hash, purpose, expires_at) "
            "VALUES (:org, :user, :token || 'challenge'::bytea, 'code', "
            "now() + interval '5 minutes')"
        ),
        params,
    )
    await connection.execute(
        text(
            "INSERT INTO mfa_credentials (org_id, user_id, secret, last_time_step) "
            "VALUES (:org, :user, 'seed-secret'::bytea, 0)"
        ),
        params,
    )
    await connection.execute(
        text(
            "INSERT INTO mfa_recovery_codes (org_id, user_id, code_hash) "
            "VALUES (:org, :user, 'seed-code'::bytea)"
        ),
        params,
    )


async def seed_one_org(
    connection: AsyncConnection, slug: str
) -> tuple[UUID, bytes, UUID, UUID, dict[str, UUID]]:
    """Seed one org and one row per org-scoped table inside the current transaction."""
    org_id = (await connection.execute(text("SELECT uuidv7()"))).scalar_one()
    await set_context(connection, org_id)
    params = {"org": org_id, "slug": slug, "token": slug.encode() * 4}
    await connection.execute(
        text("INSERT INTO orgs (id, name, slug) VALUES (:org, :slug, :slug)"), params
    )
    user_id = (
        await connection.execute(
            text(
                "INSERT INTO users (org_id, username, display_name, password_hash) "
                "VALUES (:org, :slug || '-owner', 'Owner', 'hash') RETURNING id"
            ),
            params,
        )
    ).scalar_one()
    role_id = (
        await connection.execute(
            text(
                "INSERT INTO roles (org_id, key, name) VALUES (:org, 'owner', 'Owner') RETURNING id"
            ),
            params,
        )
    ).scalar_one()
    params |= {"user": user_id, "role": role_id}
    await connection.execute(
        text(
            "INSERT INTO role_grants (role_id, org_id, permission_key, scope) "
            "VALUES (:role, :org, 'job.view', 'all')"
        ),
        params,
    )
    await connection.execute(
        text("INSERT INTO user_roles (user_id, role_id, org_id) VALUES (:user, :role, :org)"),
        params,
    )
    await connection.execute(
        text(
            "INSERT INTO sessions (org_id, user_id, token_hash, expires_at) "
            "VALUES (:org, :user, :token, now() + interval '1 hour')"
        ),
        params,
    )
    await connection.execute(
        text(
            "INSERT INTO audit_log (org_id, actor_id, action, entity_type) "
            "VALUES (:org, :user, 'seed', 'org')"
        ),
        params,
    )
    engine_ids = await seed_engine_rows(connection, params)
    return org_id, params["token"], user_id, role_id, engine_ids


@pytest_asyncio.fixture
async def two_orgs(owner_engine: AsyncEngine, migrated_db: None) -> TwoOrgs:
    """Commit orgs A and B, each with one row in every org-scoped table."""
    async with owner_engine.begin() as connection:
        org_a, token_a, user_a, _, engine_a = await seed_one_org(connection, "a")
        org_b, token_b, user_b, role_b, engine_b = await seed_one_org(connection, "b")
    return TwoOrgs(
        a=org_a,
        b=org_b,
        token_hash_a=token_a,
        token_hash_b=token_b,
        user_b=user_b,
        role_b=role_b,
        engine_b=engine_b,
        user_a=user_a,
        engine_a=engine_a,
    )


async def set_grant_scope(
    owner_engine: AsyncEngine, org_id: UUID, role_key: str, permission: str, scope: str
) -> None:
    """Rewrite one grant's scope of a role (call before the user logs in)."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_id)
        result = await session.execute(
            text(
                "UPDATE role_grants SET scope = :scope WHERE permission_key = :permission "
                "AND role_id = (SELECT id FROM roles WHERE key = :role_key)"
            ),
            {"scope": scope, "permission": permission, "role_key": role_key},
        )
        # A silent no-op would make the calling test vacuous.
        assert result.rowcount == 1, f"{role_key} has no {permission} grant"


@asynccontextmanager
async def job_row_locked(
    owner_engine: AsyncEngine, org_id: UUID, job_id: UUID
) -> AsyncIterator[AsyncConnection]:
    """Hold FOR UPDATE on the job row in an open transaction (like a concurrent status change)."""
    async with owner_engine.connect() as connection, connection.begin():
        await connection.execute(
            text("SELECT set_config('app.org_id', :org_id, true)"), {"org_id": str(org_id)}
        )
        await connection.execute(
            text("SELECT id FROM jobs WHERE id = :job_id FOR UPDATE"), {"job_id": job_id}
        )
        yield connection


async def assert_still_blocked(task: asyncio.Task[object]) -> None:
    """Assert the task is waiting (on a row lock) rather than finished."""
    done, _ = await asyncio.wait({task}, timeout=0.5)
    assert not done, "the request should be waiting for the job row lock"


@pytest.fixture(scope="session")
def mailpit_server() -> Iterator[MailpitServer]:
    """One Mailpit process for the whole session (shared by the email and action tests)."""
    yield from start_mailpit()


@pytest.fixture
def mailpit(mailpit_server: MailpitServer) -> MailpitServer:
    """The shared Mailpit with an empty mailbox."""
    mailpit_server.clear()
    return mailpit_server
