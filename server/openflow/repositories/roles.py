"""Role and grant queries (only the pieces authorization needs)."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core.mfa_policy import MfaPolicy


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


@dataclass(frozen=True)
class UserAccess:
    """A user with the role keys and raw (permission_key, scope) grants from all roles."""

    user_id: UUID
    username: str
    display_name: str
    email: str | None
    is_active: bool
    password_expires_at: datetime | None
    mfa_policy: MfaPolicy
    role_keys: list[str]
    grants: list[tuple[str, str]]


async def list_user_access(
    session: AsyncSession, org_id: UUID, *, active_only: bool = False, user_id: UUID | None = None
) -> list[UserAccess]:
    """The org's users with their roles and grants, in one query; user_id narrows to one."""
    result = await session.execute(
        text(
            "SELECT users.id, users.username, users.display_name, users.email, "
            "users.is_active, users.password_expires_at, users.mfa_policy, "
            "ARRAY(SELECT roles.key FROM user_roles "
            "JOIN roles ON roles.id = user_roles.role_id AND roles.org_id = user_roles.org_id "
            "WHERE user_roles.user_id = users.id AND user_roles.org_id = users.org_id"
            ") AS role_keys, "
            "ARRAY(SELECT ARRAY[role_grants.permission_key, role_grants.scope] FROM user_roles "
            "JOIN role_grants ON role_grants.role_id = user_roles.role_id "
            "AND role_grants.org_id = user_roles.org_id "
            "WHERE user_roles.user_id = users.id AND user_roles.org_id = users.org_id"
            ") AS grants "
            "FROM users WHERE users.org_id = :org_id "
            "AND (users.is_active OR NOT :active_only) "
            "AND (CAST(:user_id AS uuid) IS NULL OR users.id = :user_id) "
            "ORDER BY users.id"
        ),
        {"org_id": org_id, "active_only": active_only, "user_id": user_id},
    )
    return [
        UserAccess(
            row.id,
            row.username,
            row.display_name,
            row.email,
            row.is_active,
            row.password_expires_at,
            row.mfa_policy,
            list(row.role_keys),
            [(key, scope) for key, scope in row.grants],
        )
        for row in result
    ]


async def insert_role(
    session: AsyncSession,
    *,
    org_id: UUID,
    key: str,
    name: str,
    preset_key: str | None,
    is_locked: bool,
) -> UUID:
    """Insert a role and return its id (the tenant context must already be set)."""
    result = await session.execute(
        text(
            "INSERT INTO roles (org_id, key, name, preset_key, is_locked) "
            "VALUES (:org_id, :key, :name, :preset_key, :is_locked) RETURNING id"
        ),
        {
            "org_id": org_id,
            "key": key,
            "name": name,
            "preset_key": preset_key,
            "is_locked": is_locked,
        },
    )
    return result.scalar_one()


async def insert_grants(
    session: AsyncSession, *, org_id: UUID, role_id: UUID, grants: dict[str, str]
) -> None:
    """Insert one role_grants row per (permission_key, scope) in a single statement batch."""
    # Nothing to insert for a role without grants.
    if not grants:
        return
    await session.execute(
        text(
            "INSERT INTO role_grants (role_id, org_id, permission_key, scope) "
            "VALUES (:role_id, :org_id, :permission_key, :scope)"
        ),
        [
            {"role_id": role_id, "org_id": org_id, "permission_key": key, "scope": scope}
            for key, scope in grants.items()
        ],
    )


async def assign_role(session: AsyncSession, *, org_id: UUID, user_id: UUID, role_id: UUID) -> None:
    """Give the user the role (both must belong to the org in the tenant context)."""
    await session.execute(
        text(
            "INSERT INTO user_roles (user_id, role_id, org_id) VALUES (:user_id, :role_id, :org_id)"
        ),
        {"user_id": user_id, "role_id": role_id, "org_id": org_id},
    )


async def remove_roles(session: AsyncSession, user_id: UUID) -> None:
    """Take every role from the user (the tenant context must already be set)."""
    await session.execute(
        text("DELETE FROM user_roles WHERE user_id = :user_id"), {"user_id": user_id}
    )


async def count_active_holders(session: AsyncSession, *, org_id: UUID, role_key: str) -> int:
    """Number of active users of the org holding the role (tenant context must be set)."""
    result = await session.execute(
        text(
            "SELECT count(DISTINCT users.id) FROM user_roles "
            "JOIN roles ON roles.id = user_roles.role_id AND roles.org_id = user_roles.org_id "
            "JOIN users ON users.id = user_roles.user_id AND users.org_id = user_roles.org_id "
            "WHERE user_roles.org_id = :org_id AND roles.key = :role_key AND users.is_active"
        ),
        {"org_id": org_id, "role_key": role_key},
    )
    return result.scalar_one()


async def any_role_grants_permission(
    session: AsyncSession, *, user_id: UUID, role_keys: list[str], permission_key: str
) -> bool:
    """Whether one of the named roles (in the user's org) grants the permission at any scope."""
    result = await session.execute(
        text(
            "SELECT EXISTS ("
            "SELECT 1 FROM users "
            "JOIN roles ON roles.org_id = users.org_id "
            "AND roles.key = ANY(CAST(:role_keys AS text[])) "
            "JOIN role_grants ON role_grants.role_id = roles.id "
            "AND role_grants.org_id = roles.org_id "
            "WHERE users.id = :user_id AND role_grants.permission_key = :permission_key)"
        ),
        {"user_id": user_id, "role_keys": role_keys, "permission_key": permission_key},
    )
    return result.scalar_one()


@dataclass(frozen=True)
class RoleRow:
    """A role's own columns."""

    id: UUID
    key: str
    name: str
    preset_key: str | None
    is_locked: bool


async def list_roles(session: AsyncSession, *, org_id: UUID) -> list[RoleRow]:
    """All roles of the org ordered by key."""
    result = await session.execute(
        text(
            "SELECT id, key, name, preset_key, is_locked FROM roles "
            "WHERE org_id = :org_id ORDER BY key"
        ),
        {"org_id": org_id},
    )
    return [RoleRow(row.id, row.key, row.name, row.preset_key, row.is_locked) for row in result]


async def list_org_grants(session: AsyncSession, *, org_id: UUID) -> list[tuple[UUID, str, str]]:
    """(role_id, permission_key, scope) for every grant of every role of the org."""
    result = await session.execute(
        text(
            "SELECT role_id, permission_key, scope FROM role_grants "
            "WHERE org_id = :org_id ORDER BY permission_key"
        ),
        {"org_id": org_id},
    )
    return [(row.role_id, row.permission_key, row.scope) for row in result]
