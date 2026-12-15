"""Authenticator credential and recovery code queries (the tenant context must be set)."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class Credential:
    """A user's encrypted secret and the last time step already accepted."""

    secret: bytes
    last_time_step: int


async def has_credential(session: AsyncSession, user_id: UUID) -> bool:
    """Whether the user has an authenticator set up."""
    result = await session.execute(
        text("SELECT 1 FROM mfa_credentials WHERE user_id = :user_id"), {"user_id": user_id}
    )
    return result.first() is not None


async def lock_credential(session: AsyncSession, user_id: UUID) -> Credential | None:
    """Read the user's credential and lock it until the transaction ends."""
    result = await session.execute(
        text(
            "SELECT secret, last_time_step FROM mfa_credentials WHERE user_id = :user_id FOR UPDATE"
        ),
        {"user_id": user_id},
    )
    row = result.first()
    if row is None:
        return None
    return Credential(row.secret, row.last_time_step)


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


async def store_time_step(session: AsyncSession, user_id: UUID, time_step: int) -> None:
    """Record an accepted time step; the guard keeps it from ever moving backwards."""
    await session.execute(
        text(
            "UPDATE mfa_credentials SET last_time_step = :time_step "
            "WHERE user_id = :user_id AND last_time_step < :time_step"
        ),
        {"user_id": user_id, "time_step": time_step},
    )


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
