"""Users of an organization as the list and the form show them."""

from collections.abc import Mapping
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core.authz import Principal, combine_grants, covers
from openflow.core.mfa_policy import MfaPolicy, grants_require_mfa, requires_mfa
from openflow.core.permissions import Scope
from openflow.repositories import mfa as mfa_repository
from openflow.repositories import roles as roles_repository
from openflow.schemas.roles import RoleOut
from openflow.schemas.users import (
    ManagedUserOut,
    MfaState,
    RoleOptionOut,
    UserFormOptionsOut,
)
from openflow.services import roles as roles_service

USER_DEACTIVATE_PERMISSION = "user.deactivate"
# Holding either one is what lets a caller change other users at all.
CHANGE_PERMISSIONS = (roles_service.ROLE_MANAGE_PERMISSION, USER_DEACTIVATE_PERMISSION)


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
        mfa=mfa_state(user.mfa_policy, grants, enrolled=enrolled, mfa_required=mfa_required),
        mfa_policy=user.mfa_policy,
        is_self=is_self,
        can_manage=can_change and not is_self and covers(principal.grants, grants),
    )


def mfa_state(
    policy: MfaPolicy, grants: Mapping[str, Scope], *, enrolled: bool, mfa_required: bool
) -> MfaState:
    """on with an authenticator; required when one is due but not set up; else off."""
    if enrolled:
        return "on"
    if mfa_required and requires_mfa(policy, grants):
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


async def form_options(
    session: AsyncSession, principal: Principal, *, mfa_required: bool
) -> UserFormOptionsOut:
    """The org's roles, which of them the caller may hand out, the permission areas and MFA."""
    roles = await roles_service.list_roles(session, principal.org_id)
    return UserFormOptionsOut(
        roles=[
            RoleOptionOut(
                key=role.key,
                name=role.name,
                grants=role.grants,
                assignable=is_assignable(principal.grants, role),
                requires_mfa=grants_require_mfa(role_grants(role)),
            )
            for role in roles
        ],
        areas=roles_service.permission_catalog(),
        mfa_enforced=mfa_required,
    )


def role_grants(role: RoleOut) -> dict[str, Scope]:
    """The role's grants with typed scopes."""
    # The scopes come from role_grants, whose check constraint allows only Scope values.
    return combine_grants(list(role.grants.items()))


def is_assignable(admin_grants: Mapping[str, Scope], role: RoleOut) -> bool:
    """Whether the admin covers every grant of the role."""
    return covers(admin_grants, role_grants(role))
