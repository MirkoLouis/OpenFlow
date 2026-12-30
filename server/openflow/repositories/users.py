"""User queries."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core.mfa_policy import MfaPolicy

# By the database clock. make_interval is strict: no days gives NULL.
EXPIRY_AFTER_VALID_DAYS = "now() + make_interval(days => CAST(:valid_days AS integer))"


async def insert_user(
    session: AsyncSession,
    *,
    org_id: UUID,
    username: str,
    display_name: str,
    password_hash: str,
    email: str | None = None,
    valid_days: int | None = None,
    ask_about_mfa: bool = False,
) -> UUID:
    """Insert an active user and return its id (the tenant context must already be set).

    valid_days makes the password temporary. ask_about_mfa lets the user decide at the first
    sign-in whether their account requires MFA.
    """
    result = await session.execute(
        text(
            "INSERT INTO users "
            "(org_id, username, email, display_name, password_hash, password_expires_at, "
            "mfa_choice_pending) "
            "VALUES (:org_id, :username, :email, :display_name, :password_hash, "
            f"{EXPIRY_AFTER_VALID_DAYS}, :ask_about_mfa) RETURNING id"
        ),
        {
            "org_id": org_id,
            "username": username,
            "email": email,
            "display_name": display_name,
            "password_hash": password_hash,
            "valid_days": valid_days,
            "ask_about_mfa": ask_about_mfa,
        },
    )
    return result.scalar_one()


async def update_profile(
    session: AsyncSession,
    user_id: UUID,
    *,
    username: str,
    display_name: str,
    email: str | None,
) -> None:
    """Change the user's own fields (the tenant context must already be set)."""
    await session.execute(
        text(
            "UPDATE users SET username = :username, display_name = :display_name, "
            "email = :email WHERE id = :user_id"
        ),
        {"user_id": user_id, "username": username, "display_name": display_name, "email": email},
    )


async def set_active(session: AsyncSession, user_id: UUID, *, active: bool) -> None:
    """Turn the user on or off (the tenant context must already be set)."""
    await session.execute(
        text("UPDATE users SET is_active = :active WHERE id = :user_id"),
        {"user_id": user_id, "active": active},
    )


@dataclass(frozen=True)
class LoginCandidate:
    """What the login check needs to know about the user behind a username."""

    id: UUID
    org_id: UUID
    password_hash: str
    is_active: bool
    password_temporary: bool
    password_expired: bool


# What a LoginCandidate is read from. Expiry is judged by the database clock.
LOGIN_COLUMNS = (
    "id, org_id, password_hash, is_active, password_expires_at IS NOT NULL AS password_temporary, "
    "COALESCE(password_expires_at <= clock_timestamp(), false) AS password_expired"
)


@dataclass(frozen=True)
class UserProfile:
    """Public profile fields of a user."""

    id: UUID
    username: str
    display_name: str


async def find_login_candidate(session: AsyncSession, username: str) -> LoginCandidate | None:
    """Look the user up by username through the RLS-bypassing auth function (no org context)."""
    return await read_candidate(
        session, f"SELECT {LOGIN_COLUMNS} FROM auth_find_user(:username)", {"username": username}
    )


async def lock_login(session: AsyncSession, user_id: UUID) -> LoginCandidate | None:
    """Read the user again and hold off password changes and deactivation until commit.

    The tenant context must already be set.
    """
    return await read_candidate(
        session,
        f"SELECT {LOGIN_COLUMNS} FROM users WHERE id = :user_id FOR SHARE",
        {"user_id": user_id},
    )


async def lock_user(session: AsyncSession, user_id: UUID) -> LoginCandidate | None:
    """Lock the user's row for a change (the tenant context must already be set)."""
    # Not FOR UPDATE: a session insert takes KEY SHARE on the user, so a sign-in that holds its
    # challenge could deadlock with it.
    return await read_candidate(
        session,
        f"SELECT {LOGIN_COLUMNS} FROM users WHERE id = :user_id FOR NO KEY UPDATE",
        {"user_id": user_id},
    )


async def read_candidate(
    session: AsyncSession, statement: str, parameters: dict[str, object]
) -> LoginCandidate | None:
    """Run one of the fixed queries over LOGIN_COLUMNS; None when it finds no user."""
    result = await session.execute(text(statement), parameters)
    row = result.first()
    if row is None:
        return None
    return LoginCandidate(
        row.id,
        row.org_id,
        row.password_hash,
        row.is_active,
        row.password_temporary,
        row.password_expired,
    )


async def set_password(
    session: AsyncSession, user_id: UUID, password_hash: str, *, valid_days: int | None
) -> None:
    """Store a password hash; valid_days makes it temporary, None makes it the user's own.

    The tenant context must already be set.
    """
    await session.execute(
        text(
            "UPDATE users SET password_hash = :password_hash, "
            f"password_expires_at = {EXPIRY_AFTER_VALID_DAYS} "
            "WHERE id = :user_id"
        ),
        {"user_id": user_id, "password_hash": password_hash, "valid_days": valid_days},
    )


async def get_profile(session: AsyncSession, user_id: UUID) -> UserProfile:
    """Load id, username and display name (the tenant context must already be set)."""
    result = await session.execute(
        text("SELECT id, username, display_name FROM users WHERE id = :user_id"),
        {"user_id": user_id},
    )
    row = result.one()
    return UserProfile(row.id, row.username, row.display_name)


@dataclass(frozen=True)
class MfaSettings:
    """Whether the user must use MFA, and whether they are still to be asked themselves."""

    policy: MfaPolicy
    choice_pending: bool


async def get_mfa_settings(session: AsyncSession, user_id: UUID) -> MfaSettings:
    """Read the user's MFA setting (the tenant context must already be set)."""
    result = await session.execute(
        text("SELECT mfa_policy, mfa_choice_pending FROM users WHERE id = :user_id"),
        {"user_id": user_id},
    )
    row = result.one()
    return MfaSettings(row.mfa_policy, row.mfa_choice_pending)


async def close_mfa_question(session: AsyncSession, user_id: UUID) -> None:
    """Never ask the first owner about MFA again; the setting stays as it is."""
    await session.execute(
        text("UPDATE users SET mfa_choice_pending = false WHERE id = :user_id"),
        {"user_id": user_id},
    )


async def set_mfa_policy(session: AsyncSession, user_id: UUID, policy: MfaPolicy) -> None:
    """Store the user's MFA setting; whoever decided it, there is nothing left to ask.

    The tenant context must already be set.
    """
    await session.execute(
        text(
            "UPDATE users SET mfa_policy = :policy, mfa_choice_pending = false WHERE id = :user_id"
        ),
        {"user_id": user_id, "policy": policy},
    )
