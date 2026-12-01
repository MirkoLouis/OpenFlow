"""Session queries (only the pieces authentication needs)."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def resolve_session(session: AsyncSession, token_hash: bytes) -> tuple[UUID, UUID] | None:
    """Return (user_id, org_id) of an unexpired session of an active user, else None."""
    result = await session.execute(
        text("SELECT user_id, org_id FROM auth_resolve_session(:token_hash)"),
        {"token_hash": token_hash},
    )
    row = result.first()
    if row is None:
        return None
    return row.user_id, row.org_id


async def touch_last_seen(session: AsyncSession, token_hash: bytes) -> None:
    """Set last_seen_at = now() for the session (the tenant context must already be set)."""
    await session.execute(
        text("UPDATE sessions SET last_seen_at = now() WHERE token_hash = :token_hash"),
        {"token_hash": token_hash},
    )
