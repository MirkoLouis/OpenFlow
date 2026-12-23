"""Users of an organization: the list, creating and editing.

Every change to a user starts with start_change (start_user_change for an existing user): it
is the only way to reach a write. Lock order: organization, user, MFA credential, login
challenge, sessions.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from openflow.core import audit, error_catalog
from openflow.core.authz import Principal, combine_grants, covers, not_authenticated
from openflow.core.errors import AppError
from openflow.core.mfa_policy import grants_require_mfa
from openflow.core.permissions import Scope
from openflow.core.security import hash_password
from openflow.core.temporary_password import TEMPORARY_PASSWORD_DAYS, new_temporary_password
from openflow.repositories import mfa as mfa_repository
from openflow.repositories import orgs as orgs_repository
from openflow.repositories import roles as roles_repository
from openflow.repositories import users as users_repository
from openflow.schemas.roles import RoleOut
from openflow.schemas.users import (
    CreatedUserOut,
    ManagedUserOut,
    MfaState,
    RoleOptionOut,
    UserCreate,
    UserFormOptionsOut,
    UserUpdate,
)
from openflow.services import roles as roles_service
from openflow.services.orgs import require_valid_email, unique_conflicts
from openflow.services.step_up import PasswordCheck, prove_password
from openflow.services.usernames import normalize_username

USER_INVITE_PERMISSION = "user.invite"
USER_DEACTIVATE_PERMISSION = "user.deactivate"
# Holding either one is what lets a caller change other users at all.
CHANGE_PERMISSIONS = (roles_service.ROLE_MANAGE_PERMISSION, USER_DEACTIVATE_PERMISSION)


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


async def start_change(
    session: AsyncSession, principal: Principal, permission: str, check: PasswordCheck
) -> dict[str, Scope]:
    """Prove the admin's password, lock the organization and return the admin's grants now."""
    # Before the lock: the password hash is slow to check by design.
    await prove_password(session, principal.user_id, check)
    await orgs_repository.lock_org(session, principal.org_id)
    # What the request was let in with may be outdated by a change that held the lock.
    admin = await find_user(session, principal.org_id, principal.user_id)
    if admin is None or not admin.is_active:
        raise not_authenticated()
    grants = combine_grants(admin.grants)
    if permission not in grants:
        raise AppError(error_catalog.AUTHZ_MISSING_PERMISSION, details={"permission": permission})
    return grants


async def start_user_change(
    session: AsyncSession,
    principal: Principal,
    permission: str,
    check: PasswordCheck,
    user_id: UUID,
) -> UserChange:
    """start_change, then lock the user and require that the admin covers their privileges."""
    admin_grants = await start_change(session, principal, permission, check)
    await users_repository.lock_user(session, user_id)
    user = await find_user(session, principal.org_id, user_id)
    if user is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND)
    if not covers(admin_grants, combine_grants(user.grants)):
        raise AppError(error_catalog.USER_NOT_MANAGEABLE)
    return UserChange(admin_grants, user)


async def find_user(
    session: AsyncSession, org_id: UUID, user_id: UUID
) -> roles_repository.UserAccess | None:
    """One user of the org with roles and grants, or None."""
    found = await roles_repository.list_user_access(session, org_id, user_id=user_id)
    return found[0] if found else None


async def list_users(
    session: AsyncSession, principal: Principal, *, mfa_required: bool
) -> list[ManagedUserOut]:
    """Every user of the caller's org, inactive ones too, sorted by display name."""
    users = await roles_repository.list_user_access(session, principal.org_id)
    enrolled = await mfa_repository.list_enrolled_user_ids(session, principal.org_id)
    users.sort(key=lambda user: (user.display_name.casefold(), user.username.casefold()))
    return [
        present(principal, user, enrolled=user.user_id in enrolled, mfa_required=mfa_required)
        for user in users
    ]


def present(
    principal: Principal,
    user: roles_repository.UserAccess,
    *,
    enrolled: bool,
    mfa_required: bool,
) -> ManagedUserOut:
    """The user as the caller sees them."""
    grants = combine_grants(user.grants)
    is_self = user.user_id == principal.user_id
    can_change = any(principal.has(key) for key in CHANGE_PERMISSIONS)
    return ManagedUserOut(
        id=user.user_id,
        username=user.username,
        display_name=user.display_name,
        email=user.email,
        role_keys=sorted(user.role_keys),
        grants=dict(grants),
        is_active=user.is_active,
        password_expires_at=user.password_expires_at,
        mfa=mfa_state(grants, enrolled=enrolled, mfa_required=mfa_required),
        is_self=is_self,
        can_manage=can_change and not is_self and covers(principal.grants, grants),
    )


def mfa_state(grants: Mapping[str, Scope], *, enrolled: bool, mfa_required: bool) -> MfaState:
    """on with an authenticator; required when one is due but not set up; else off."""
    if enrolled:
        return "on"
    if mfa_required and grants_require_mfa(grants):
        return "required"
    return "off"


async def present_stored(
    session: AsyncSession, principal: Principal, user_id: UUID, *, mfa_required: bool
) -> ManagedUserOut:
    """Read a just written user back and present them."""
    user = await find_user(session, principal.org_id, user_id)
    assert user is not None
    enrolled = await mfa_repository.has_credential(session, user_id)
    return present(principal, user, enrolled=enrolled, mfa_required=mfa_required)


async def form_options(session: AsyncSession, principal: Principal) -> UserFormOptionsOut:
    """The org's roles, which of them the caller may hand out, and the permission areas."""
    roles = await roles_service.list_roles(session, principal.org_id)
    return UserFormOptionsOut(
        roles=[
            RoleOptionOut(
                key=role.key,
                name=role.name,
                grants=role.grants,
                assignable=is_assignable(principal.grants, role),
            )
            for role in roles
        ],
        areas=roles_service.permission_catalog(),
    )


def is_assignable(admin_grants: Mapping[str, Scope], role: RoleOut) -> bool:
    """Whether the admin covers every grant of the role."""
    # The scopes come from role_grants, whose check constraint allows only Scope values.
    return covers(admin_grants, combine_grants(list(role.grants.items())))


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


def checked_profile(fields: UserCreate, stored_username: str | None = None) -> Profile:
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
) -> None:
    """Audit the roles before and after and the names of the changed fields, never their values."""
    old_roles = [] if before is None else sorted(before.role_keys)
    new_values = {
        "username": after.username,
        "display_name": after.display_name,
        "email": after.email,
        "role_keys": role_keys,
    }
    old_values = {
        "username": None if before is None else before.username,
        "display_name": None if before is None else before.display_name,
        "email": None if before is None else before.email,
        "role_keys": old_roles,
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
    temporary_password = new_temporary_password()
    # Hashed before start_change, so the organization is not locked for it.
    password_hash = await run_in_threadpool(hash_password, temporary_password)
    admin_grants = await start_change(session, principal, USER_INVITE_PERMISSION, check)
    profile = checked_profile(fields)
    role_ids = await resolve_roles(session, principal.org_id, admin_grants, fields.role_keys)
    async with unique_conflicts(session):
        user_id = await users_repository.insert_user(
            session,
            org_id=principal.org_id,
            username=profile.username,
            display_name=profile.display_name,
            email=profile.email,
            password_hash=password_hash,
            valid_days=TEMPORARY_PASSWORD_DAYS,
        )
    await assign_roles(session, principal.org_id, user_id, role_ids)
    await record_user_change(
        session, principal, "user.created", user_id, None, profile, list(role_ids)
    )
    user = await present_stored(session, principal, user_id, mfa_required=mfa_required)
    return CreatedUserOut(user=user, temporary_password=temporary_password)


async def update_user(
    session: AsyncSession,
    principal: Principal,
    user_id: UUID,
    fields: UserUpdate,
    check: PasswordCheck,
    *,
    mfa_required: bool,
) -> ManagedUserOut:
    """Change a user's profile and roles; nobody changes their own roles."""
    change = await start_user_change(
        session, principal, roles_service.ROLE_MANAGE_PERMISSION, check, user_id
    )
    current_keys = set(change.user.role_keys)
    # Before the own-account check, so a stale form of one's own says that it is stale.
    if set(fields.expected_role_keys) != current_keys:
        raise AppError(error_catalog.USER_CHANGED)
    roles_change = set(fields.role_keys) != current_keys
    if roles_change and user_id == principal.user_id:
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
    if roles_change:
        await roles_repository.remove_roles(session, user_id)
        await assign_roles(session, principal.org_id, user_id, role_ids)
    await roles_service.assert_owner_invariant(session, principal.org_id)
    await record_user_change(
        session, principal, "user.updated", user_id, change.user, profile, list(role_ids)
    )
    return await present_stored(session, principal, user_id, mfa_required=mfa_required)
