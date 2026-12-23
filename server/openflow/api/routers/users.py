"""User administration endpoints: list, create and edit."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from openflow.api.routers.auth import app_settings, client_address, login_rate_limiter
from openflow.core.authz import Principal, require
from openflow.core.config import Settings
from openflow.core.db import DbSession
from openflow.core.rate_limit import LoginRateLimiter
from openflow.schemas.users import (
    CreatedUserOut,
    ManagedUserOut,
    UserCreate,
    UserFormOptionsOut,
    UserUpdate,
)
from openflow.services import user_changes as user_changes_service
from openflow.services import users as users_service
from openflow.services.roles import ROLE_MANAGE_PERMISSION, USER_VIEW_PERMISSION
from openflow.services.step_up import PasswordCheck

router = APIRouter(prefix="/users", tags=["users"])


@router.get("")
async def list_users(
    session: DbSession,
    principal: Annotated[Principal, Depends(require(USER_VIEW_PERMISSION))],
    settings: Annotated[Settings, Depends(app_settings)],
) -> list[ManagedUserOut]:
    """Every user of the caller's org."""
    return await users_service.list_users(session, principal, mfa_required=settings.mfa_required)


@router.get("/form-options")
async def form_options(
    session: DbSession,
    principal: Annotated[Principal, Depends(require(USER_VIEW_PERMISSION))],
) -> UserFormOptionsOut:
    """The roles and permission areas of the user form."""
    return await users_service.form_options(session, principal)


@router.post("", status_code=201)
async def create_user(
    body: UserCreate,
    request: Request,
    session: DbSession,
    principal: Annotated[Principal, Depends(require(user_changes_service.USER_INVITE_PERMISSION))],
    settings: Annotated[Settings, Depends(app_settings)],
    limiter: Annotated[LoginRateLimiter, Depends(login_rate_limiter)],
) -> CreatedUserOut:
    """Create a user and answer with their temporary password, once."""
    check = PasswordCheck(body.password, client_address(request), limiter)
    return await user_changes_service.create_user(
        session, principal, body, check, mfa_required=settings.mfa_required
    )


@router.put("/{user_id}")
async def update_user(
    user_id: UUID,
    body: UserUpdate,
    request: Request,
    session: DbSession,
    principal: Annotated[Principal, Depends(require(ROLE_MANAGE_PERMISSION))],
    settings: Annotated[Settings, Depends(app_settings)],
    limiter: Annotated[LoginRateLimiter, Depends(login_rate_limiter)],
) -> ManagedUserOut:
    """Change a user's username, name, email address and roles."""
    check = PasswordCheck(body.password, client_address(request), limiter)
    return await user_changes_service.update_user(
        session, principal, user_id, body, check, mfa_required=settings.mfa_required
    )
