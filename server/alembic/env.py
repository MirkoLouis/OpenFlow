"""Alembic environment: async engine on MIGRATION_DATABASE_URL (owner role)."""

import asyncio
import os

from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

import openflow.models  # noqa: F401  (registers tables on Base.metadata)
from alembic import context
from openflow.models.base import Base

target_metadata = Base.metadata


def migration_url() -> str:
    """Return the owner URL: programmatic override first, else straight from the environment."""
    override = context.config.attributes.get("migration_url")
    # Programmatic callers (the test suite) pass an already validated URL.
    if override:
        return str(override)
    url = os.environ.get("MIGRATION_DATABASE_URL")
    # Fail with a clear message instead of a connection error against a default URL.
    if not url:
        raise RuntimeError("MIGRATION_DATABASE_URL is not set; run inside `nix develop`")
    return url


def run_migrations(connection: Connection) -> None:
    """Run all pending migrations on a synchronous connection facade."""
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Open an async connection as the owner and run migrations on it."""
    engine = create_async_engine(migration_url())
    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)
    await engine.dispose()


# Offline mode is intentionally unsupported: migrations execute DDL and role grants directly.
if context.is_offline_mode():
    raise RuntimeError("Offline migrations are not supported")
asyncio.run(run_async_migrations())
