"""Changes to users of an organization: create, edit, new password, reset MFA, turn off and on.

Every change to a user starts with start_change (start_user_change for an existing user): it
is the only way to reach a write. Lock order: organization, user, login challenge, sessions;
remove_mfa, which also locks the MFA credential, explains its own.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from openflow.core import audit, error_catalog
from openflow.core.authz import Principal, combine_grants, covers, not_authenticated
from openflow.core.errors import AppError
from openflow.core.mfa_policy import MfaPolicy
from openflow.core.permissions import Scope
from openflow.core.security import hash_password
from openflow.core.temporary_password import TEMPORARY_PASSWORD_DAYS, new_temporary_password
from openflow.repositories import login_challenges as challenges_repository
from openflow.repositories import mfa as mfa_repository
from openflow.repositories import orgs as orgs_repository
from openflow.repositories import roles as roles_repository
from openflow.repositories import sessions as sessions_repository
from openflow.repositories import users as users_repository
from openflow.schemas.users import (
    CreatedUserOut,
    ManagedUserOut,
    UserCreate,
    UserFields,
    UserUpdate,
)
from openflow.services import mfa as mfa_service
from openflow.services import roles as roles_service
from openflow.services.orgs import require_valid_email, unique_conflicts
from openflow.services.step_up import PasswordCheck, prove_password
from openflow.services.usernames import normalize_username
from openflow.services.users import (
    USER_DEACTIVATE_PERMISSION,
    find_user,
    is_assignable,
    present_stored,
)

USER_INVITE_PERMISSION = "user.invite"


@dataclass(frozen=True)
class Profile:
    """The checked, normalized profile fields of a request."""

    username: str
    display_name: str
    email: str | None


@dataclass(frozen=True)
class UserChange:
    """A started change to one user: both sides as read after the locks."""

    admin_grants: Mapping[str, Scope]
    user: roles_repository.UserAccess


# Slow work of a change, such as hashing: it runs for a proven admin and before any lock.
BeforeLock = Callable[[], Awaitable[None]]


class TemporaryPassword:
    """A new temporary password; its slow hash is made by make_hash."""

    # Left unset until then, so storing it without the hash fails instead of writing a blank.
    password_hash: str

    def __init__(self) -> None:
        """Draw the password."""
        self.password = new_temporary_password()

    async def make_hash(self) -> None:
        """Hash the password off the event loop."""
        self.password_hash = await run_in_threadpool(hash_password, self.password)


async def start_change(
    session: AsyncSession,
    principal: Principal,
    permission: str,
    check: PasswordCheck,
    *,
    before_lock: BeforeLock | None = None,
) -> dict[str, Scope]:
    """Prove the admin's password, lock the organization and return the admin's grants now."""
    # Checking and making a password hash are slow by design: nobody waits for the lock
    # meanwhile, and a refused password pays for no new hash.
    await prove_password(session, principal.user_id, check)
    if before_lock is not None:
        await before_lock()
    await orgs_repository.lock_org(session, principal.org_id)
    # What the request was let in with may be outdated by a change that held the lock.
    admin = await find_user(session, principal.org_id, principal.user_id)
    if admin is None or not admin.is_active:
        raise not_authenticated()
    grants = combine_grants(admin.grants)
    require_grant(grants, permission)
    return grants


def require_grant(grants: Mapping[str, Scope], permission: str) -> None:
    """Raise authz.missing_permission when the permission is not among the grants."""
    if permission not in grants:
        raise AppError(error_catalog.AUTHZ_MISSING_PERMISSION, details={"permission": permission})


async def start_user_change(
    session: AsyncSession,
    principal: Principal,
    permission: str,
    check: PasswordCheck,
    user_id: UUID,
    *,
    before_lock: BeforeLock | None = None,
) -> UserChange:
    """start_change, then lock the user and require that the admin covers their privileges."""
    admin_grants = await start_change(
        session, principal, permission, check, before_lock=before_lock
    )
    await users_repository.lock_user(session, user_id)
    user = await find_user(session, principal.org_id, user_id)
    if user is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND)
    if not covers(admin_grants, combine_grants(user.grants)):
        raise AppError(error_catalog.USER_NOT_MANAGEABLE)
    return UserChange(admin_grants, user)


async def start_action_on_another_user(
    session: AsyncSession,
    principal: Principal,
    permission: str,
    check: PasswordCheck,
    user_id: UUID,
    *,
    before_lock: BeforeLock | None = None,
) -> UserChange:
    """start_user_change for the actions that nobody takes on their own account."""
    change = await start_user_change(
        session, principal, permission, check, user_id, before_lock=before_lock
    )
    if user_id == principal.user_id:
        raise AppError(error_catalog.USER_OWN_ACCOUNT)
    return change


async def end_sign_ins(session: AsyncSession, user_id: UUID) -> None:
    """Delete the user's sign-in in progress, then every session."""
    # The MFA credential is not locked: none changes, and confirm_enrollment locks the session
    # before the credential, so taking it first could deadlock. Deleting the challenge waits
    # for a /mfa/verify or /mfa/setup that holds it; the next delete then sees its session.
    await challenges_repository.delete_for_user(session, user_id)
    await sessions_repository.delete_sessions_of_user(session, user_id)


async def record_account_action(
    session: AsyncSession, principal: Principal, action: str, user: roles_repository.UserAccess
) -> None:
    """Audit an action that leaves the roles as they are."""
    roles = sorted(user.role_keys)
    await audit.record(
        session,
        org_id=principal.org_id,
        actor_id=principal.user_id,
        action=action,
        entity_type="user",
        entity_id=user.user_id,
        data={"roles_before": roles, "roles_after": roles},
    )


async def resolve_roles(
    session: AsyncSession, org_id: UUID, admin_grants: Mapping[str, Scope], role_keys: list[str]
) -> dict[str, UUID]:
    """The requested roles as key -> id, each one within the admin's own privileges."""
    wanted = sorted(set(role_keys))
    if not wanted:
        raise AppError(error_catalog.USER_ROLE_REQUIRED)
    by_key = {role.key: role for role in await roles_service.list_roles(session, org_id)}
    # An unknown key, another organization's included, is answered like a role too big.
    if not all(key in by_key and is_assignable(admin_grants, by_key[key]) for key in wanted):
        raise AppError(error_catalog.USER_ROLE_NOT_ASSIGNABLE)
    return {key: by_key[key].id for key in wanted}


def checked_username(raw: str, stored: str | None) -> str:
    """The username to keep: the stored one as it is, else a new one in today's format."""
    # Names from before the format rules may break them and stay usable.
    if stored is not None and raw.strip() == stored:
        return stored
    return normalize_username(raw)


def checked_profile(fields: UserFields, stored_username: str | None = None) -> Profile:
    """Normalize the profile fields, or raise the matching validation error."""
    username = checked_username(fields.username, stored_username)
    display_name = fields.display_name.strip()
    # Postgres text cannot hold NUL.
    if not display_name or "\x00" in display_name:
        raise AppError(error_catalog.USER_INVALID_NAME)
    email = (fields.email or "").strip() or None
    require_valid_email(email)
    return Profile(username, display_name, email)


async def assign_roles(
    session: AsyncSession, org_id: UUID, user_id: UUID, role_ids: Mapping[str, UUID]
) -> None:
    """Give the user each of the roles."""
    for role_id in role_ids.values():
        await roles_repository.assign_role(session, org_id=org_id, user_id=user_id, role_id=role_id)


async def record_user_change(
    session: AsyncSession,
    principal: Principal,
    action: str,
    user_id: UUID,
    before: roles_repository.UserAccess | None,
    after: Profile,
    role_keys: list[str],
    mfa_policy: MfaPolicy,
) -> None:
    """Audit roles and MFA setting before and after, and which fields changed.

    The values of the other fields are never recorded.
    """
    old_policy = None if before is None else before.mfa_policy
    old_roles = [] if before is None else sorted(before.role_keys)
    new_values = {
        "username": after.username,
        "display_name": after.display_name,
        "email": after.email,
        "role_keys": role_keys,
        "mfa_policy": mfa_policy,
    }
    old_values = {
        "username": None if before is None else before.username,
        "display_name": None if before is None else before.display_name,
        "email": None if before is None else before.email,
        "role_keys": old_roles,
        "mfa_policy": old_policy,
    }
    await audit.record(
        session,
        org_id=principal.org_id,
        actor_id=principal.user_id,
        action=action,
        entity_type="user",
        entity_id=user_id,
        data={
            "roles_before": old_roles,
            "roles_after": role_keys,
            "mfa_policy_before": old_policy,
            "mfa_policy_after": mfa_policy,
            "changed": sorted(
                name for name, value in new_values.items() if value != old_values[name]
            ),
        },
    )


async def create_user(
    session: AsyncSession,
    principal: Principal,
    fields: UserCreate,
    check: PasswordCheck,
    *,
    mfa_required: bool,
) -> CreatedUserOut:
    """Create a user with a temporary password, which is returned only here."""
    temporary = TemporaryPassword()
    admin_grants = await start_change(
        session, principal, USER_INVITE_PERMISSION, check, before_lock=temporary.make_hash
    )
    # Deciding it is an edit's right; an inviter leaves it to the roles.
    if fields.mfa_policy != "roles":
        require_grant(admin_grants, roles_service.ROLE_MANAGE_PERMISSION)
    profile = checked_profile(fields)
    role_ids = await resolve_roles(session, principal.org_id, admin_grants, fields.role_keys)
    async with unique_conflicts(session):
        user_id = await users_repository.insert_user(
            session,
            org_id=principal.org_id,
            username=profile.username,
            display_name=profile.display_name,
            email=profile.email,
            password_hash=temporary.password_hash,
            valid_days=TEMPORARY_PASSWORD_DAYS,
        )
    if fields.mfa_policy != "roles":
        await users_repository.set_mfa_policy(session, user_id, fields.mfa_policy)
    await assign_roles(session, principal.org_id, user_id, role_ids)
    await record_user_change(
        session,
        principal,
        "user.created",
        user_id,
        None,
        profile,
        list(role_ids),
        fields.mfa_policy,
    )
    user = await present_stored(session, principal, user_id, mfa_required=mfa_required)
    return CreatedUserOut(user=user, temporary_password=temporary.password)


async def update_user(
    session: AsyncSession,
    principal: Principal,
    user_id: UUID,
    fields: UserUpdate,
    check: PasswordCheck,
    *,
    mfa_required: bool,
) -> ManagedUserOut:
    """Change a user's profile, roles and MFA setting; one's own profile only."""
    change = await start_user_change(
        session, principal, roles_service.ROLE_MANAGE_PERMISSION, check, user_id
    )
    current_keys = set(change.user.role_keys)
    # Before the own-account check, so a stale form of one's own says that it is stale.
    if (
        set(fields.expected_role_keys) != current_keys
        or fields.expected_mfa_policy != change.user.mfa_policy
    ):
        raise AppError(error_catalog.USER_CHANGED)
    roles_change = set(fields.role_keys) != current_keys
    policy_change = fields.mfa_policy != change.user.mfa_policy
    if (roles_change or policy_change) and user_id == principal.user_id:
        raise AppError(error_catalog.USER_OWN_ACCOUNT)
    profile = checked_profile(fields, change.user.username)
    role_ids = await resolve_roles(session, principal.org_id, change.admin_grants, fields.role_keys)
    async with unique_conflicts(session):
        await users_repository.update_profile(
            session,
            user_id,
            username=profile.username,
            display_name=profile.display_name,
            email=profile.email,
        )
    # Only a change: saving a name must not answer the question the first owner is still asked.
    if policy_change:
        await users_repository.set_mfa_policy(session, user_id, fields.mfa_policy)
    if roles_change:
        await roles_repository.remove_roles(session, user_id)
        await assign_roles(session, principal.org_id, user_id, role_ids)
    await roles_service.assert_owner_invariant(session, principal.org_id)
    await record_user_change(
        session,
        principal,
        "user.updated",
        user_id,
        change.user,
        profile,
        list(role_ids),
        fields.mfa_policy,
    )
    return await present_stored(session, principal, user_id, mfa_required=mfa_required)


async def give_temporary_password(
    session: AsyncSession, principal: Principal, user_id: UUID, check: PasswordCheck
) -> str:
    """Replace the user's password by a temporary one, which is returned only here."""
    temporary = TemporaryPassword()
    change = await start_action_on_another_user(
        session,
        principal,
        roles_service.ROLE_MANAGE_PERMISSION,
        check,
        user_id,
        before_lock=temporary.make_hash,
    )
    await users_repository.set_password(
        session, user_id, temporary.password_hash, valid_days=TEMPORARY_PASSWORD_DAYS
    )
    await end_sign_ins(session, user_id)
    await record_account_action(session, principal, "user.temporary_password_set", change.user)
    return temporary.password


async def reset_mfa(
    session: AsyncSession, principal: Principal, user_id: UUID, check: PasswordCheck
) -> None:
    """Remove a lost authenticator and sign the user out; nothing happens without one."""
    await start_action_on_another_user(
        session, principal, roles_service.ROLE_MANAGE_PERMISSION, check, user_id
    )
    if not await mfa_repository.has_credential(session, user_id):
        return
    await mfa_service.remove_mfa(session, user_id)
    await audit.record(
        session,
        org_id=principal.org_id,
        actor_id=principal.user_id,
        action="auth.mfa_reset",
        entity_type="user",
        entity_id=user_id,
        data={"via": "admin"},
    )


async def deactivate_user(
    session: AsyncSession, principal: Principal, user_id: UUID, check: PasswordCheck
) -> None:
    """Turn the user off and sign them out; nothing happens when they are off already."""
    change = await start_action_on_another_user(
        session, principal, USER_DEACTIVATE_PERMISSION, check, user_id
    )
    if not change.user.is_active:
        return
    await users_repository.set_active(session, user_id, active=False)
    await end_sign_ins(session, user_id)
    await roles_service.assert_owner_invariant(session, principal.org_id)
    await record_account_action(session, principal, "user.deactivated", change.user)


async def reactivate_user(
    session: AsyncSession, principal: Principal, user_id: UUID, check: PasswordCheck
) -> None:
    """Turn the user on again, signed out; nothing happens when they are on already."""
    change = await start_action_on_another_user(
        session, principal, USER_DEACTIVATE_PERMISSION, check, user_id
    )
    if change.user.is_active:
        return
    await users_repository.set_active(session, user_id, active=True)
    # A deactivation made by other means, such as SQL, left the sessions and challenge behind.
    await end_sign_ins(session, user_id)
    await record_account_action(session, principal, "user.reactivated", change.user)
