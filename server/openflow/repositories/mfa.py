"""Authenticator credential and recovery code queries (the tenant context must be set)."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class Credential:
    """A user's encrypted secret, the last time step accepted and the state of the lock."""

    secret: bytes
    last_time_step: int
    failed_attempts: int
    # Whole seconds left on the lock by the database clock (at least 1), None when not locked.
    locked_seconds_left: int | None


async def has_credential(session: AsyncSession, user_id: UUID) -> bool:
    """Whether the user has an authenticator set up."""
    result = await session.execute(
        text("SELECT 1 FROM mfa_credentials WHERE user_id = :user_id"), {"user_id": user_id}
    )
    return result.first() is not None


async def lock_credential(session: AsyncSession, user_id: UUID) -> Credential | None:
    """Read the user's credential and lock it until the transaction ends."""
    # clock_timestamp() is the time of the read, not of the transaction start: a request that
    # waited for the row lock must not judge the lock by a clock from before the wait.
    result = await session.execute(
        text(
            "SELECT secret, last_time_step, failed_attempts, "
            "CASE WHEN locked_until > clock_timestamp() "
            "THEN GREATEST(1, CEIL(EXTRACT(EPOCH FROM locked_until - clock_timestamp())))::int "
            "END AS locked_seconds_left "
            "FROM mfa_credentials WHERE user_id = :user_id FOR UPDATE"
        ),
        {"user_id": user_id},
    )
    row = result.first()
    if row is None:
        return None
    return Credential(row.secret, row.last_time_step, row.failed_attempts, row.locked_seconds_left)


async def insert_credential(
    session: AsyncSession, *, org_id: UUID, user_id: UUID, secret: bytes, last_time_step: int
) -> None:
    """Create the user's credential with the time step that confirmed it already spent."""
    await session.execute(
        text(
            "INSERT INTO mfa_credentials (org_id, user_id, secret, last_time_step) "
            "VALUES (:org_id, :user_id, :secret, :last_time_step)"
        ),
        {
            "org_id": org_id,
            "user_id": user_id,
            "secret": secret,
            "last_time_step": last_time_step,
        },
    )


async def replace_secret(
    session: AsyncSession, user_id: UUID, *, secret: bytes, last_time_step: int
) -> None:
    """Swap in a newly confirmed authenticator; wrong guesses and the lock start over."""
    await session.execute(
        text(
            "UPDATE mfa_credentials SET secret = :secret, last_time_step = :last_time_step, "
            "failed_attempts = 0, locked_until = NULL WHERE user_id = :user_id"
        ),
        {"user_id": user_id, "secret": secret, "last_time_step": last_time_step},
    )


async def store_time_step(session: AsyncSession, user_id: UUID, time_step: int) -> None:
    """Record an accepted time step and clear the wrong guesses and the lock.

    The guard keeps the time step from ever moving backwards.
    """
    await session.execute(
        text(
            "UPDATE mfa_credentials SET last_time_step = :time_step, "
            "failed_attempts = 0, locked_until = NULL "
            "WHERE user_id = :user_id AND last_time_step < :time_step"
        ),
        {"user_id": user_id, "time_step": time_step},
    )


async def clear_failures(session: AsyncSession, user_id: UUID) -> None:
    """Reset the wrong guesses and the lock after a correct recovery code."""
    await session.execute(
        text(
            "UPDATE mfa_credentials SET failed_attempts = 0, locked_until = NULL "
            "WHERE user_id = :user_id"
        ),
        {"user_id": user_id},
    )


async def record_failure(
    session: AsyncSession, user_id: UUID, *, failed_attempts: int, lock_minutes: int | None
) -> None:
    """Store the new count and, when a lock starts, its end by the database clock."""
    await session.execute(
        text(
            "UPDATE mfa_credentials SET failed_attempts = :failed_attempts, "
            "locked_until = CASE WHEN CAST(:lock_minutes AS int) IS NULL THEN locked_until "
            "ELSE clock_timestamp() + make_interval(mins => CAST(:lock_minutes AS int)) END "
            "WHERE user_id = :user_id"
        ),
        {"user_id": user_id, "failed_attempts": failed_attempts, "lock_minutes": lock_minutes},
    )


async def spend_recovery_code(session: AsyncSession, user_id: UUID, code_hash: bytes) -> bool:
    """Use up the user's recovery code; True only for the one request that spent it."""
    # The user_id check is not optional: row level security only separates organizations.
    result = await session.execute(
        text(
            "UPDATE mfa_recovery_codes SET used_at = now() "
            "WHERE user_id = :user_id AND code_hash = :code_hash AND used_at IS NULL "
            "RETURNING id"
        ),
        {"user_id": user_id, "code_hash": code_hash},
    )
    return result.first() is not None


async def count_unused_recovery_codes(session: AsyncSession, user_id: UUID) -> int:
    """How many recovery codes of the user are still unspent."""
    result = await session.execute(
        text(
            "SELECT count(*) FROM mfa_recovery_codes WHERE user_id = :user_id AND used_at IS NULL"
        ),
        {"user_id": user_id},
    )
    return int(result.scalar_one())


async def insert_recovery_codes(
    session: AsyncSession, *, org_id: UUID, user_id: UUID, code_hashes: list[bytes]
) -> None:
    """Store the hashes of a fresh set of recovery codes."""
    # One statement per code keeps the parameters simple; there are only ten.
    for code_hash in code_hashes:
        await session.execute(
            text(
                "INSERT INTO mfa_recovery_codes (org_id, user_id, code_hash) "
                "VALUES (:org_id, :user_id, :code_hash)"
            ),
            {"org_id": org_id, "user_id": user_id, "code_hash": code_hash},
        )


async def delete_recovery_codes(session: AsyncSession, user_id: UUID) -> None:
    """Delete all recovery codes of the user, spent or not."""
    # The user_id check is not optional: row level security only separates organizations.
    await session.execute(
        text("DELETE FROM mfa_recovery_codes WHERE user_id = :user_id"), {"user_id": user_id}
    )


async def delete_credential(session: AsyncSession, user_id: UUID) -> None:
    """Delete the user's authenticator credential."""
    # The user_id check is not optional: row level security only separates organizations.
    await session.execute(
        text("DELETE FROM mfa_credentials WHERE user_id = :user_id"), {"user_id": user_id}
    )


async def list_enrolled_user_ids(session: AsyncSession, org_id: UUID) -> set[UUID]:
    """Ids of the org's users who have an authenticator (tenant context must be set)."""
    result = await session.execute(
        text("SELECT user_id FROM mfa_credentials WHERE org_id = :org_id"), {"org_id": org_id}
    )
    return set(result.scalars())
