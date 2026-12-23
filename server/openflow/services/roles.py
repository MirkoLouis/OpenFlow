"""Preset roles and the role safety invariants."""

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import error_catalog
from openflow.core.authz import merge_widest_scope
from openflow.core.errors import AppError
from openflow.core.permissions import REGISTRY, Scope, expand_dependencies
from openflow.repositories import roles as roles_repository
from openflow.schemas.roles import PermissionAreaOut, PermissionOut, RoleOut

OWNER_ROLE_KEY = "owner"
ROLE_MANAGE_PERMISSION = "role.manage"
# Registry area of the queue-administration keys, reserved for owner and hr_admin.
OPERATIONS_AREA = "Operations"
# The user list is need-to-know: owner and hr_admin only among the presets.
USER_VIEW_PERMISSION = "user.view"


@dataclass(frozen=True)
class PresetRole:
    """A role every new org starts with: display name, grants (key -> scope), lock flag."""

    name: str
    grants: dict[str, Scope]
    locked: bool


def with_dependencies(explicit: dict[str, Scope]) -> dict[str, Scope]:
    """Add each key's missing dependencies at the (widest) scope of the keys requiring them."""
    resolved = dict(explicit)
    # Explicit grants always win; only dependencies not granted explicitly are added.
    for key, scope in explicit.items():
        for dependency in expand_dependencies([key]) - {key}:
            if dependency in explicit:
                continue
            existing = resolved.get(dependency)
            resolved[dependency] = (
                scope if existing is None else merge_widest_scope(existing, scope)
            )
    return resolved


def keys_where(predicate: Callable[[str], bool], scope: Scope) -> dict[str, Scope]:
    """Every registry key accepted by the predicate, all at one scope."""
    return {key: scope for key in REGISTRY if predicate(key)}


def in_areas(*areas: str) -> Callable[[str], bool]:
    """Predicate: the key belongs to one of the registry areas."""
    return lambda key: REGISTRY[key].area in areas


def is_view_key(key: str) -> bool:
    """Whether the verb part of the key starts with 'view' (view, view_own, view_sensitive...).

    Operations keys and user.view are excluded: the viewer preset must see neither the
    background job queue nor the user list.
    """
    if REGISTRY[key].area == OPERATIONS_AREA or key == USER_VIEW_PERMISSION:
        return False
    return key.partition(".")[2].startswith("view")


def build_presets() -> dict[str, PresetRole]:
    """Assemble the six presets from the blueprint table (dependencies expanded)."""
    recruiter_areas = in_areas(
        "Jobs", "Candidates", "Applications", "Communication", "Documents", "Reports"
    )
    recruiter = keys_where(
        lambda key: (
            (recruiter_areas(key) and key != "application.override_gate")
            or key in {"evaluation.view_own", "evaluation.view_others"}
        ),
        "all",
    )
    hiring_manager: dict[str, Scope] = dict.fromkeys(
        (
            "job.view",
            "candidate.view",
            "application.view",
            "application.move",
            "application.reject",
            "evaluation.submit",
            "evaluation.view_own",
            "evaluation.view_others",
            "document.view",
            "report.view",
        ),
        "assigned",
    )
    evaluator: dict[str, Scope] = {
        "job.view": "assigned",
        "candidate.view": "assigned",
        "application.view": "assigned",
        "evaluation.submit": "assigned",
        "evaluation.view_own": "own",
    }
    return {
        OWNER_ROLE_KEY: PresetRole("Owner", keys_where(lambda _: True, "all"), True),
        "hr_admin": PresetRole(
            "HR Admin",
            keys_where(lambda key: key not in {"org.settings", "backup.run"}, "all"),
            False,
        ),
        "recruiter": PresetRole("Recruiter", with_dependencies(recruiter), False),
        "hiring_manager": PresetRole("Hiring manager", with_dependencies(hiring_manager), False),
        "evaluator": PresetRole("Evaluator", with_dependencies(evaluator), False),
        "viewer": PresetRole("Viewer", keys_where(is_view_key, "all"), False),
    }


PRESET_ROLES: dict[str, PresetRole] = build_presets()


async def create_preset_roles(session: AsyncSession, org_id: UUID) -> dict[str, UUID]:
    """Insert the six preset roles with their grants; returns role key -> role id."""
    role_ids: dict[str, UUID] = {}
    # One role plus its grants per preset.
    for key, preset in PRESET_ROLES.items():
        role_id = await roles_repository.insert_role(
            session,
            org_id=org_id,
            key=key,
            name=preset.name,
            preset_key=key,
            is_locked=preset.locked,
        )
        await roles_repository.insert_grants(
            session, org_id=org_id, role_id=role_id, grants=dict(preset.grants)
        )
        role_ids[key] = role_id
    return role_ids


async def assert_owner_invariant(session: AsyncSession, org_id: UUID) -> None:
    """Raise role.last_owner unless an active user of the org holds the owner role."""
    holders = await roles_repository.count_active_holders(
        session, org_id=org_id, role_key=OWNER_ROLE_KEY
    )
    if holders > 0:
        return
    raise AppError(error_catalog.ROLE_LAST_OWNER)


async def assert_not_removing_own_role_manage(
    session: AsyncSession, actor_id: UUID, new_role_keys: list[str]
) -> None:
    """Raise role.self_lockout if the actor's new roles would not grant role.manage."""
    keeps_access = await roles_repository.any_role_grants_permission(
        session,
        user_id=actor_id,
        role_keys=new_role_keys,
        permission_key=ROLE_MANAGE_PERMISSION,
    )
    if keeps_access:
        return
    raise AppError(error_catalog.ROLE_SELF_LOCKOUT)


async def list_roles(session: AsyncSession, org_id: UUID) -> list[RoleOut]:
    """The org's roles sorted by key, each with its grants (key -> scope)."""
    role_rows = await roles_repository.list_roles(session, org_id=org_id)
    grant_rows = await roles_repository.list_org_grants(session, org_id=org_id)
    grants_by_role: dict[UUID, dict[str, str]] = {}
    # Group the flat grant rows by role.
    for role_id, permission_key, scope in grant_rows:
        grants_by_role.setdefault(role_id, {})[permission_key] = scope
    return [
        RoleOut(
            id=row.id,
            key=row.key,
            name=row.name,
            preset_key=row.preset_key,
            is_locked=row.is_locked,
            grants=grants_by_role.get(row.id, {}),
        )
        for row in role_rows
    ]


def permission_catalog() -> list[PermissionAreaOut]:
    """The registry grouped by area; areas and permissions keep registry order."""
    areas: dict[str, list[PermissionOut]] = {}
    # dicts keep insertion order, so the first key of an area fixes the area's position.
    for permission in REGISTRY.values():
        areas.setdefault(permission.area, []).append(
            PermissionOut(
                key=permission.key,
                label=permission.label,
                description=permission.description,
                depends_on=list(permission.depends_on),
            )
        )
    return [PermissionAreaOut(area=area, permissions=items) for area, items in areas.items()]
