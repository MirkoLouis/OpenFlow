"""User administration endpoints: list, create, edit, new password, reset MFA, turn off and on."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from openflow.api.routers.auth import app_settings, client_address, login_rate_limiter
from openflow.core.authz import Principal, require
from openflow.core.config import Settings
from openflow.core.db import DbSession
from openflow.core.rate_limit import LoginRateLimiter
from openflow.schemas.users import (
    CreatedUserOut,
    ManagedUserOut,
    PasswordStepUpRequest,
    TemporaryPasswordOut,
    UserCreate,
    UserFormOptionsOut,
    UserUpdate,
)
from openflow.services import user_changes as user_changes_service
from openflow.services import users as users_service
from openflow.services.roles import ROLE_MANAGE_PERMISSION, USER_VIEW_PERMISSION
from openflow.services.step_up import PasswordCheck

router = APIRouter(prefix="/users", tags=["users"])


def step_up_check(
    body: PasswordStepUpRequest,
    request: Request,
    limiter: Annotated[LoginRateLimiter, Depends(login_rate_limiter)],
) -> PasswordCheck:
    """The admin's password from the body, with what limits guessing it."""
    return password_check(body.password, request, limiter)


def password_check(password: str, request: Request, limiter: LoginRateLimiter) -> PasswordCheck:
    """A typed password with the caller's address and the limiter."""
    # Not a dependency itself: create and update carry the password inside their one body.
    return PasswordCheck(password, client_address(request), limiter)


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
    settings: Annotated[Settings, Depends(app_settings)],
) -> UserFormOptionsOut:
    """The roles and permission areas of the user form, and whether MFA is enforced."""
    return await users_service.form_options(session, principal, mfa_required=settings.mfa_required)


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
    check = password_check(body.password, request, limiter)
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
    """Change a user's username, name, email address, roles and MFA setting."""
    check = password_check(body.password, request, limiter)
    return await user_changes_service.update_user(
        session, principal, user_id, body, check, mfa_required=settings.mfa_required
    )


@router.post("/{user_id}/temporary-password")
async def give_temporary_password(
    user_id: UUID,
    session: DbSession,
    principal: Annotated[Principal, Depends(require(ROLE_MANAGE_PERMISSION))],
    check: Annotated[PasswordCheck, Depends(step_up_check)],
) -> TemporaryPasswordOut:
    """Sign the user out and answer with a new temporary password, once."""
    password = await user_changes_service.give_temporary_password(
        session, principal, user_id, check
    )
    return TemporaryPasswordOut(temporary_password=password)


@router.post("/{user_id}/reset-mfa", status_code=204)
async def reset_mfa(
    user_id: UUID,
    session: DbSession,
    principal: Annotated[Principal, Depends(require(ROLE_MANAGE_PERMISSION))],
    check: Annotated[PasswordCheck, Depends(step_up_check)],
) -> Response:
    """Remove the user's authenticator and recovery codes and end their sessions."""
    await user_changes_service.reset_mfa(session, principal, user_id, check)
    return Response(status_code=204)


@router.post("/{user_id}/deactivate", status_code=204)
async def deactivate_user(
    user_id: UUID,
    session: DbSession,
    principal: Annotated[Principal, Depends(require(users_service.USER_DEACTIVATE_PERMISSION))],
    check: Annotated[PasswordCheck, Depends(step_up_check)],
) -> Response:
    """Turn the user off and end their sessions."""
    await user_changes_service.deactivate_user(session, principal, user_id, check)
    return Response(status_code=204)


@router.post("/{user_id}/reactivate", status_code=204)
async def reactivate_user(
    user_id: UUID,
    session: DbSession,
    principal: Annotated[Principal, Depends(require(users_service.USER_DEACTIVATE_PERMISSION))],
    check: Annotated[PasswordCheck, Depends(step_up_check)],
) -> Response:
    """Let a deactivated user sign in again."""
    await user_changes_service.reactivate_user(session, principal, user_id, check)
    return Response(status_code=204)
