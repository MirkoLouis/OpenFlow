"""Async database engine, per-request transaction dependency and RLS org context."""

from collections.abc import AsyncIterator
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def engine_for(url: str, pool_size: int | None = None) -> AsyncEngine:
    """Create an async engine for the URL (connects lazily); pool_size overrides the default 5."""
    # hide_parameters: a logged database error must not carry addresses or password hashes.
    # Without an explicit size the SQLAlchemy default pool applies.
    if pool_size is None:
        return create_async_engine(url, pool_pre_ping=True, hide_parameters=True)
    return create_async_engine(url, pool_pre_ping=True, pool_size=pool_size, hide_parameters=True)


def session_factory_for(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Build the session factory once per engine (stored on app.state by create_app)."""
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a session inside one transaction: commit on success, roll back on error."""
    factory = cast(async_sessionmaker[AsyncSession], request.app.state.session_factory)
    async with factory() as session, session.begin():
        yield session


# Always inject the session through this alias. scope="function" makes FastAPI run the
# dependency's exit code (the COMMIT) right after the route function returns, before the
# response is sent, so a failed commit surfaces as an error response instead of a 2xx.
DbSession = Annotated[AsyncSession, Depends(get_session, scope="function")]


async def set_org_context(session: AsyncSession, org_id: UUID) -> None:
    """Bind the tenant for RLS policies; is_local=true scopes it to the current transaction."""
    await session.execute(
        text("SELECT set_config('app.org_id', :org_id, true)"),
        {"org_id": str(org_id)},
    )


def violated_constraint(error: IntegrityError) -> str | None:
    """Name of the constraint or unique index an IntegrityError violated, if the driver says."""
    return getattr(getattr(error.orig, "diag", None), "constraint_name", None)
