"""Role and grant queries (only the pieces authorization needs)."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def load_role_keys(session: AsyncSession, user_id: UUID) -> list[str]:
    """Keys of all roles assigned to the user (tenant context must already be set)."""
    result = await session.execute(
        text(
            "SELECT roles.key FROM user_roles "
            "JOIN roles ON roles.id = user_roles.role_id AND roles.org_id = user_roles.org_id "
            "WHERE user_roles.user_id = :user_id"
        ),
        {"user_id": user_id},
    )
    return [row.key for row in result]


async def load_grants(session: AsyncSession, user_id: UUID) -> list[tuple[str, str]]:
    """(permission_key, scope) rows from every role of the user; duplicates are possible."""
    result = await session.execute(
        text(
            "SELECT role_grants.permission_key, role_grants.scope FROM user_roles "
            "JOIN role_grants ON role_grants.role_id = user_roles.role_id "
            "AND role_grants.org_id = user_roles.org_id "
            "WHERE user_roles.user_id = :user_id"
        ),
        {"user_id": user_id},
    )
    return [(row.permission_key, row.scope) for row in result]
