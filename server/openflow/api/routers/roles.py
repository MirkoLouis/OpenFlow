"""Role and permission catalog endpoints (read only)."""

from typing import Annotated

from fastapi import APIRouter, Depends

from openflow.core.authz import Principal, require
from openflow.core.db import DbSession
from openflow.schemas.roles import PermissionAreaOut, RoleOut
from openflow.services import roles as roles_service

router = APIRouter(tags=["roles"])


@router.get("/permissions")
async def list_permissions(
    _principal: Annotated[Principal, Depends(require("role.manage"))],
) -> list[PermissionAreaOut]:
    """The permission registry grouped by area."""
    return roles_service.permission_catalog()


@router.get("/roles")
async def list_roles(
    session: DbSession,
    principal: Annotated[Principal, Depends(require("role.manage"))],
) -> list[RoleOut]:
    """The caller's org roles with their grants."""
    return await roles_service.list_roles(session, principal.org_id)
