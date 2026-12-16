"""User queries."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def insert_user(
    session: AsyncSession,
    *,
    org_id: UUID,
    username: str,
    display_name: str,
    password_hash: str,
    email: str | None = None,
) -> UUID:
    """Insert an active user and return its id (the tenant context must already be set)."""
    result = await session.execute(
        text(
            "INSERT INTO users (org_id, username, email, display_name, password_hash) "
            "VALUES (:org_id, :username, :email, :display_name, :password_hash) RETURNING id"
        ),
        {
            "org_id": org_id,
            "username": username,
            "email": email,
            "display_name": display_name,
            "password_hash": password_hash,
        },
    )
    return result.scalar_one()


@dataclass(frozen=True)
class LoginCandidate:
    """What the login check needs to know about the user behind a username."""

    id: UUID
    org_id: UUID
    password_hash: str
    is_active: bool


@dataclass(frozen=True)
class UserProfile:
    """Public profile fields of a user."""

    id: UUID
    username: str
    display_name: str


async def find_login_candidate(session: AsyncSession, username: str) -> LoginCandidate | None:
    """Look the user up by username through the RLS-bypassing auth function (no org context)."""
    result = await session.execute(
        text("SELECT id, org_id, password_hash, is_active FROM auth_find_user(:username)"),
        {"username": username},
    )
    row = result.first()
    if row is None:
        return None
    return LoginCandidate(row.id, row.org_id, row.password_hash, row.is_active)


async def get_profile(session: AsyncSession, user_id: UUID) -> UserProfile:
    """Load id, username and display name (the tenant context must already be set)."""
    result = await session.execute(
        text("SELECT id, username, display_name FROM users WHERE id = :user_id"),
        {"user_id": user_id},
    )
    row = result.one()
    return UserProfile(row.id, row.username, row.display_name)
