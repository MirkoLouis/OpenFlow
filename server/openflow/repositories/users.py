"""User queries."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def insert_user(
    session: AsyncSession,
    *,
    org_id: UUID,
    email: str,
    display_name: str,
    password_hash: str,
) -> UUID:
    """Insert an active user and return its id (the tenant context must already be set)."""
    result = await session.execute(
        text(
            "INSERT INTO users (org_id, email, display_name, password_hash) "
            "VALUES (:org_id, :email, :display_name, :password_hash) RETURNING id"
        ),
        {
            "org_id": org_id,
            "email": email,
            "display_name": display_name,
            "password_hash": password_hash,
        },
    )
    return result.scalar_one()
