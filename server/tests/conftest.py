"""Shared test fixtures: test DB engines, settings, HTTP client and per-test cleanup."""

import asyncio
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from alembic import command
from openflow.core.config import Settings
from openflow.core.db import engine_for, session_factory_for, set_org_context
from openflow.core.security import hash_password
from openflow.main import create_app
from openflow.repositories import roles as roles_repository
from openflow.repositories import users as users_repository
from openflow.services.orgs import create_org

TEST_DATABASE_NAME = "openflow_test"
TEST_PASSWORD = "correct horse"
SERVER_DIR = Path(__file__).resolve().parent.parent

# Lists every table with row level security enabled (org-scoped tables and orgs).
RLS_TABLES_QUERY = """
    SELECT format('%I.%I', namespace.nspname, class.relname)
    FROM pg_class AS class
    JOIN pg_namespace AS namespace ON namespace.oid = class.relnamespace
    WHERE class.relkind = 'r' AND class.relrowsecurity AND namespace.nspname = 'public'
"""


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
        allowed_origins=["http://testserver"],
        cookie_secure=False,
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
        # Table names come from pg_class (quoted by format %I), never from user input.
        await connection.execute(text(f"TRUNCATE {', '.join(table_names)} CASCADE"))


@pytest_asyncio.fixture
async def client(test_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """HTTP client bound directly to the ASGI app, sending a same-origin Origin header."""
    app = create_app(test_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
        headers={"Origin": "http://testserver"},
    ) as http_client:
        yield http_client
    await app.state.engine.dispose()


@pytest_asyncio.fixture
async def owner_session(owner_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """Session as the owner role; the open transaction is rolled back after the test."""
    async with session_factory_for(owner_engine)() as session:
        yield session
        await session.rollback()


@pytest.fixture
def cli_database_env(monkeypatch: pytest.MonkeyPatch, test_settings: Settings) -> None:
    """Point the CLI at the guarded test owner database via MIGRATION_DATABASE_URL."""
    monkeypatch.setenv(
        "MIGRATION_DATABASE_URL", require_test_database(test_settings.migration_database_url)
    )


@pytest_asyncio.fixture
async def client_no_origin(test_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """HTTP client that sends no Origin header (like a non-browser caller)."""
    app = create_app(test_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
        yield http_client
    await app.state.engine.dispose()


@dataclass(frozen=True)
class SeededUser:
    """A committed user: ids plus the plaintext login credentials."""

    org_id: UUID
    user_id: UUID
    email: str
    password: str = TEST_PASSWORD


async def seed_org(owner_engine: AsyncEngine, *, slug: str, email: str) -> SeededUser:
    """Create and commit an org with preset roles and an owner."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        created = await create_org(
            session,
            name=slug,
            slug=slug,
            owner_email=email,
            owner_password=TEST_PASSWORD,
            owner_display_name="Owner",
        )
    return SeededUser(created.org_id, created.owner_user_id, email)


async def seed_user_with_role(
    owner_engine: AsyncEngine, *, org_id: UUID, email: str, role_key: str
) -> SeededUser:
    """Add an active user holding exactly one preset role to an existing org."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_id)
        user_id = await users_repository.insert_user(
            session,
            org_id=org_id,
            email=email,
            display_name="Seeded",
            password_hash=hash_password(TEST_PASSWORD),
        )
        role_id = (
            await session.execute(
                text("SELECT id FROM roles WHERE org_id = :org_id AND key = :key"),
                {"org_id": org_id, "key": role_key},
            )
        ).scalar_one()
        await roles_repository.assign_role(session, org_id=org_id, user_id=user_id, role_id=role_id)
    return SeededUser(org_id, user_id, email)


@pytest_asyncio.fixture
async def org_a(owner_engine: AsyncEngine) -> SeededUser:
    """Committed org A with its owner."""
    return await seed_org(owner_engine, slug="org-a", email="a@x.test")


@pytest_asyncio.fixture
async def org_b(owner_engine: AsyncEngine) -> SeededUser:
    """Committed org B with its owner (distinct email and slug)."""
    return await seed_org(owner_engine, slug="org-b", email="b@x.test")


@pytest_asyncio.fixture
async def evaluator_a(owner_engine: AsyncEngine, org_a: SeededUser) -> SeededUser:
    """A user of org A who holds only the evaluator preset role."""
    return await seed_user_with_role(
        owner_engine, org_id=org_a.org_id, email="eval@x.test", role_key="evaluator"
    )
