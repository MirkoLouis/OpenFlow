"""Session queries (only the pieces authentication needs)."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class ResolvedSession:
    """The owner of a live session and when its second factor was verified (None: never)."""

    user_id: UUID
    org_id: UUID
    mfa_verified_at: datetime | None


async def resolve_session(session: AsyncSession, token_hash: bytes) -> ResolvedSession | None:
    """Return the unexpired session of an active user, else None."""
    result = await session.execute(
        text("SELECT user_id, org_id, mfa_verified_at FROM auth_resolve_session(:token_hash)"),
        {"token_hash": token_hash},
    )
    row = result.first()
    if row is None:
        return None
    return ResolvedSession(row.user_id, row.org_id, row.mfa_verified_at)


async def touch_last_seen(session: AsyncSession, token_hash: bytes) -> None:
    """Set last_seen_at = now() for the session (the tenant context must already be set)."""
    await session.execute(
        text("UPDATE sessions SET last_seen_at = now() WHERE token_hash = :token_hash"),
        {"token_hash": token_hash},
    )


async def insert_session(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    token_hash: bytes,
    ttl_hours: int,
    mfa_verified: bool,
) -> None:
    """Insert a session expiring ttl_hours from now (the tenant context must already be set).

    mfa_verified stamps mfa_verified_at with now(); otherwise it stays NULL.
    """
    await session.execute(
        text(
            "INSERT INTO sessions (org_id, user_id, token_hash, expires_at, mfa_verified_at) "
            "VALUES (:org_id, :user_id, :token_hash, now() + make_interval(hours => :ttl_hours), "
            "CASE WHEN :mfa_verified THEN now() END)"
        ),
        {
            "org_id": org_id,
            "user_id": user_id,
            "token_hash": token_hash,
            "ttl_hours": ttl_hours,
            "mfa_verified": mfa_verified,
        },
    )


async def delete_session(session: AsyncSession, token_hash: bytes) -> None:
    """Delete the session row (the tenant context must already be set)."""
    await session.execute(
        text("DELETE FROM sessions WHERE token_hash = :token_hash"),
        {"token_hash": token_hash},
    )


async def delete_sessions_of_user(session: AsyncSession, user_id: UUID) -> None:
    """Delete every session of the user (the tenant context must already be set)."""
    # The user_id check is not optional: row level security only separates organizations.
    await session.execute(
        text("DELETE FROM sessions WHERE user_id = :user_id"), {"user_id": user_id}
    )
