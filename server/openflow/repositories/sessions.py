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


async def insert_session(
    session: AsyncSession, *, org_id: UUID, user_id: UUID, token_hash: bytes, ttl_hours: int
) -> None:
    """Insert a session expiring ttl_hours from now (the tenant context must already be set)."""
    await session.execute(
        text(
            "INSERT INTO sessions (org_id, user_id, token_hash, expires_at) "
            "VALUES (:org_id, :user_id, :token_hash, now() + make_interval(hours => :ttl_hours))"
        ),
        {"org_id": org_id, "user_id": user_id, "token_hash": token_hash, "ttl_hours": ttl_hours},
    )


async def delete_session(session: AsyncSession, token_hash: bytes) -> None:
    """Delete the session row (the tenant context must already be set)."""
    await session.execute(
        text("DELETE FROM sessions WHERE token_hash = :token_hash"),
        {"token_hash": token_hash},
    )
