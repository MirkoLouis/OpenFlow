"""Async database engine, per-request transaction dependency and RLS org context."""

from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def engine_for(url: str) -> AsyncEngine:
    """Create an async engine for the given SQLAlchemy URL (connects lazily)."""
    return create_async_engine(url, pool_pre_ping=True)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a session inside one transaction: commit on success, roll back on error."""
    session_factory = async_sessionmaker(request.app.state.engine, expire_on_commit=False)
    async with session_factory() as session, session.begin():
        yield session


async def set_org_context(session: AsyncSession, org_id: UUID) -> None:
    """Bind the tenant for RLS policies; is_local=true scopes it to the current transaction."""
    await session.execute(
        text("SELECT set_config('app.org_id', :org_id, true)"),
        {"org_id": str(org_id)},
    )
