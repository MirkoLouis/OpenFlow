"""Authentication endpoints: login, logout and the current user."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from openflow.core.authz import Principal, authenticated, public_route
from openflow.core.config import Settings
from openflow.core.db import DbSession
from openflow.core.rate_limit import LoginRateLimiter
from openflow.core.security import SESSION_COOKIE
from openflow.schemas.auth import LoginRequest, MeResponse
from openflow.services import auth as auth_service

router = APIRouter(prefix="/auth", tags=["auth"])

# Used when the ASGI server reports no peer address (never trust X-Forwarded-For).
UNKNOWN_CLIENT = "unknown"


def app_settings(request: Request) -> Settings:
    """The application settings stored on app.state."""
    return request.app.state.settings


def login_rate_limiter(request: Request) -> LoginRateLimiter:
    """The per-app login rate limiter stored on app.state."""
    return request.app.state.login_rate_limiter


def cookie_attributes(settings: Settings) -> dict[str, object]:
    """Attributes shared by setting and clearing the session cookie."""
    return {
        "key": SESSION_COOKIE,
        "path": "/",
        "httponly": True,
        "samesite": "lax",
        "secure": settings.cookie_secure,
    }


@router.post("/login", dependencies=[Depends(public_route())])
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: DbSession,
    settings: Annotated[Settings, Depends(app_settings)],
    limiter: Annotated[LoginRateLimiter, Depends(login_rate_limiter)],
) -> MeResponse:
    """Verify credentials, start a session and set the cookie."""
    client_ip = request.client.host if request.client else UNKNOWN_CLIENT
    result = await auth_service.login(
        session,
        limiter,
        email=body.email,
        password=body.password,
        client_ip=client_ip,
        ttl_hours=settings.session_ttl_hours,
    )
    response.set_cookie(
        value=result.token,
        max_age=settings.session_ttl_hours * 3600,
        **cookie_attributes(settings),  # pyright: ignore[reportArgumentType]
    )
    return result.me


@router.post("/logout", status_code=204, dependencies=[Depends(public_route())])
async def logout(
    request: Request,
    session: DbSession,
    settings: Annotated[Settings, Depends(app_settings)],
) -> Response:
    """Revoke the session behind the cookie (if any) and clear the cookie."""
    await auth_service.logout(session, request.cookies.get(SESSION_COOKIE))
    response = Response(status_code=204)
    response.delete_cookie(**cookie_attributes(settings))  # pyright: ignore[reportArgumentType]
    return response


@router.get("/me")
async def me(
    session: DbSession,
    principal: Annotated[Principal, Depends(authenticated())],
) -> MeResponse:
    """The logged-in user, org, roles and effective permission scopes."""
    return await auth_service.build_me(session, principal)
