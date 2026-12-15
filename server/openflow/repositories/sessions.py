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


async def delete_other_sessions(
    session: AsyncSession, *, user_id: UUID, keep_token_hash: bytes
) -> None:
    """Delete every session of the user except the given one."""
    # The user_id check is not optional: row level security only separates organizations.
    await session.execute(
        text("DELETE FROM sessions WHERE user_id = :user_id AND token_hash <> :keep_token_hash"),
        {"user_id": user_id, "keep_token_hash": keep_token_hash},
    )


async def rotate_session(
    session: AsyncSession,
    *,
    user_id: UUID,
    token_hash: bytes,
    new_token_hash: bytes,
    mfa_verified: bool,
) -> bool:
    """Give the session a new token and drop its pending setup; False when it is gone.

    mfa_verified stamps mfa_verified_at with now(); otherwise it becomes NULL. The session
    still ends when it would have.
    """
    result = await session.execute(
        text(
            "UPDATE sessions SET token_hash = :new_token_hash, "
            "mfa_verified_at = CASE WHEN :mfa_verified THEN now() END, "
            "pending_mfa_secret = NULL, pending_mfa_replaces = NULL, "
            "pending_mfa_expires_at = NULL, pending_mfa_failures = 0 "
            "WHERE user_id = :user_id AND token_hash = :token_hash RETURNING id"
        ),
        {
            "user_id": user_id,
            "token_hash": token_hash,
            "new_token_hash": new_token_hash,
            "mfa_verified": mfa_verified,
        },
    )
    return result.first() is not None


@dataclass(frozen=True)
class PendingSetup:
    """A started MFA setup: the encrypted secret, what it replaces and its wrong codes so far."""

    secret: bytes
    replaces: bool
    failures: int


async def store_pending_setup(
    session: AsyncSession,
    token_hash: bytes,
    *,
    secret: bytes,
    replaces: bool,
    lifetime_minutes: int,
) -> None:
    """Keep a started setup on its session, replacing an earlier one."""
    await session.execute(
        text(
            "UPDATE sessions SET pending_mfa_secret = :secret, pending_mfa_replaces = :replaces, "
            "pending_mfa_expires_at = now() + make_interval(mins => :lifetime_minutes), "
            "pending_mfa_failures = 0 "
            "WHERE token_hash = :token_hash"
        ),
        {
            "token_hash": token_hash,
            "secret": secret,
            "replaces": replaces,
            "lifetime_minutes": lifetime_minutes,
        },
    )


async def lock_pending_setup(session: AsyncSession, token_hash: bytes) -> PendingSetup | None:
    """Read and lock the session's started setup; None when there is none or it has lapsed."""
    result = await session.execute(
        text(
            "SELECT pending_mfa_secret, pending_mfa_replaces, pending_mfa_failures FROM sessions "
            "WHERE token_hash = :token_hash AND pending_mfa_expires_at > clock_timestamp() "
            "FOR UPDATE"
        ),
        {"token_hash": token_hash},
    )
    row = result.first()
    if row is None:
        return None
    return PendingSetup(row.pending_mfa_secret, row.pending_mfa_replaces, row.pending_mfa_failures)


async def count_setup_failure(session: AsyncSession, token_hash: bytes) -> None:
    """Count a wrong code for the session's started setup (its row must be locked)."""
    await session.execute(
        text(
            "UPDATE sessions SET pending_mfa_failures = pending_mfa_failures + 1 "
            "WHERE token_hash = :token_hash"
        ),
        {"token_hash": token_hash},
    )


async def drop_pending_setup(session: AsyncSession, token_hash: bytes) -> None:
    """Forget the session's started setup; the session itself goes on."""
    await session.execute(
        text(
            "UPDATE sessions SET pending_mfa_secret = NULL, pending_mfa_replaces = NULL, "
            "pending_mfa_expires_at = NULL, pending_mfa_failures = 0 "
            "WHERE token_hash = :token_hash"
        ),
        {"token_hash": token_hash},
    )
