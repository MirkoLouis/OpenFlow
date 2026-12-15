"""Login challenge queries: a correct password waiting for its second step."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class Challenge:
    """A live challenge: its owner, what it allows and the encrypted secret of a setup."""

    user_id: UUID
    org_id: UUID
    purpose: str
    pending_secret: bytes | None


async def resolve(session: AsyncSession, token_hash: bytes) -> Challenge | None:
    """Find a live challenge of an active user before the organization is known."""
    result = await session.execute(
        text(
            "SELECT user_id, org_id, purpose, pending_secret "
            "FROM auth_resolve_login_challenge(:token_hash)"
        ),
        {"token_hash": token_hash},
    )
    row = result.first()
    if row is None:
        return None
    return Challenge(row.user_id, row.org_id, row.purpose, row.pending_secret)


async def replace_for_user(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    token_hash: bytes,
    purpose: str,
    pending_secret: bytes | None,
    lifetime_minutes: int,
) -> None:
    """Store the user's one challenge, replacing any earlier one (tenant context must be set)."""
    await session.execute(
        text(
            "INSERT INTO login_challenges "
            "(org_id, user_id, token_hash, purpose, pending_secret, expires_at) "
            "VALUES (:org_id, :user_id, :token_hash, :purpose, :pending_secret, "
            "now() + make_interval(mins => :lifetime_minutes)) "
            "ON CONFLICT (org_id, user_id) DO UPDATE SET "
            "token_hash = EXCLUDED.token_hash, purpose = EXCLUDED.purpose, "
            "pending_secret = EXCLUDED.pending_secret, created_at = now(), "
            "expires_at = EXCLUDED.expires_at"
        ),
        {
            "org_id": org_id,
            "user_id": user_id,
            "token_hash": token_hash,
            "purpose": purpose,
            "pending_secret": pending_secret,
            "lifetime_minutes": lifetime_minutes,
        },
    )


async def lock_live(session: AsyncSession, token_hash: bytes) -> Challenge | None:
    """Read the challenge again and lock it; None when it was used, replaced or has expired.

    The tenant context must be set. The user must still be active.
    """
    result = await session.execute(
        text(
            "SELECT c.user_id, c.org_id, c.purpose, c.pending_secret "
            "FROM login_challenges AS c JOIN users AS u ON u.id = c.user_id "
            "WHERE c.token_hash = :token_hash AND c.expires_at > now() AND u.is_active "
            "FOR UPDATE OF c"
        ),
        {"token_hash": token_hash},
    )
    row = result.first()
    if row is None:
        return None
    return Challenge(row.user_id, row.org_id, row.purpose, row.pending_secret)


async def consume(session: AsyncSession, token_hash: bytes) -> bool:
    """Delete the challenge; True only for the one caller that removed it."""
    result = await session.execute(
        text("DELETE FROM login_challenges WHERE token_hash = :token_hash RETURNING id"),
        {"token_hash": token_hash},
    )
    return result.first() is not None


async def delete_for_user(session: AsyncSession, user_id: UUID) -> None:
    """Delete the user's challenge (the tenant context must already be set)."""
    # The user_id check is not optional: row level security only separates organizations.
    await session.execute(
        text("DELETE FROM login_challenges WHERE user_id = :user_id"), {"user_id": user_id}
    )
