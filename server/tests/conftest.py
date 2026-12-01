"""Shared test fixtures: test DB engines, settings, HTTP client and per-test cleanup."""

import os
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.config import Settings
from openflow.core.db import engine_for
from openflow.main import create_app

TEST_DATABASE_NAME = "openflow_test"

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


@pytest_asyncio.fixture(autouse=True)
async def truncate_org_scoped_tables(owner_engine: AsyncEngine) -> None:
    """Empty every RLS table before each test (a no-op while none exist)."""
    async with owner_engine.begin() as connection:
        result = await connection.execute(text(RLS_TABLES_QUERY))
        table_names = [row[0] for row in result]
        # Nothing to clean until migrations create RLS tables.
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
