"""Authentication endpoints: login, logout and the current user."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from openflow.core.authz import Principal, authenticated, public_route
from openflow.core.config import Settings
from openflow.core.db import DbSession
from openflow.core.mfa_secrets import SecretCipher
from openflow.core.rate_limit import LoginRateLimiter
from openflow.core.security import LOGIN_CHALLENGE_COOKIE, SESSION_COOKIE
from openflow.schemas.auth import (
    LoginRequest,
    LoginResponse,
    MeResponse,
    MfaChoiceRequest,
    MfaChoiceResponse,
    MfaCodeResponse,
    MfaSetupResponse,
    NewPasswordRequest,
    NewPasswordResponse,
    SignedInResponse,
)
from openflow.services import auth as auth_service
from openflow.services import mfa_choice as mfa_choice_service
from openflow.services import new_password as new_password_service
from openflow.services.auth import LoginResult
from openflow.services.login_challenge import ChallengeIssued

router = APIRouter(prefix="/auth", tags=["auth"])

# Used when the ASGI server reports no peer address (never trust X-Forwarded-For).
UNKNOWN_CLIENT = "unknown"


def app_settings(request: Request) -> Settings:
    """The application settings stored on app.state."""
    return request.app.state.settings


def login_rate_limiter(request: Request) -> LoginRateLimiter:
    """The per-app login rate limiter stored on app.state."""
    return request.app.state.login_rate_limiter


def secret_cipher(request: Request) -> SecretCipher:
    """The per-app cipher for authenticator secrets stored on app.state."""
    return request.app.state.secret_cipher


def cookie_attributes(settings: Settings) -> dict[str, object]:
    """Attributes shared by setting and clearing the session cookie."""
    return {
        "key": SESSION_COOKIE,
        "path": "/",
        "httponly": True,
        "samesite": "lax",
        "secure": settings.cookie_secure,
    }


def challenge_cookie_attributes(settings: Settings) -> dict[str, object]:
    """Attributes of the login challenge cookie, which only /api/auth ever sees."""
    return {
        "key": LOGIN_CHALLENGE_COOKIE,
        "path": "/api/auth",
        "httponly": True,
        "samesite": "strict",
        "secure": settings.cookie_secure,
    }


def client_address(request: Request) -> str:
    """The peer address that the password limiter counts by."""
    return request.client.host if request.client else UNKNOWN_CLIENT


def start_session(response: Response, settings: Settings, token: str) -> None:
    """Set the session cookie and drop the challenge cookie that led here."""
    response.set_cookie(
        value=token,
        max_age=settings.session_ttl_hours * 3600,
        **cookie_attributes(settings),  # pyright: ignore[reportArgumentType]
    )
    response.delete_cookie(**challenge_cookie_attributes(settings))  # pyright: ignore[reportArgumentType]


@router.post("/login", dependencies=[Depends(public_route())])
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: DbSession,
    settings: Annotated[Settings, Depends(app_settings)],
    limiter: Annotated[LoginRateLimiter, Depends(login_rate_limiter)],
    cipher: Annotated[SecretCipher, Depends(secret_cipher)],
) -> LoginResponse:
    """Verify the password, then open a session or hand out a login challenge."""
    result = await auth_service.login(
        session,
        limiter,
        username=body.username,
        password=body.password,
        client_ip=client_address(request),
        ttl_hours=settings.session_ttl_hours,
        mfa_required=settings.mfa_required,
        cipher=cipher,
    )
    return answer_sign_in(response, settings, result)


@router.post("/new-password", dependencies=[Depends(public_route())])
async def new_password(
    body: NewPasswordRequest,
    request: Request,
    response: Response,
    session: DbSession,
    settings: Annotated[Settings, Depends(app_settings)],
    limiter: Annotated[LoginRateLimiter, Depends(login_rate_limiter)],
    cipher: Annotated[SecretCipher, Depends(secret_cipher)],
) -> LoginResponse:
    """Replace a temporary password; the login challenge cookie proves it was typed."""
    result = await new_password_service.choose_password(
        session,
        limiter,
        request.cookies.get(LOGIN_CHALLENGE_COOKIE),
        body.new_password,
        cipher=cipher,
        ttl_hours=settings.session_ttl_hours,
        mfa_required=settings.mfa_required,
    )
    return answer_sign_in(response, settings, result)


@router.post("/mfa-choice", dependencies=[Depends(public_route())])
async def mfa_choice(
    body: MfaChoiceRequest,
    request: Request,
    response: Response,
    session: DbSession,
    settings: Annotated[Settings, Depends(app_settings)],
    cipher: Annotated[SecretCipher, Depends(secret_cipher)],
) -> LoginResponse:
    """Store the first owner's answer; the login challenge cookie proves the password."""
    result = await mfa_choice_service.choose_mfa(
        session,
        request.cookies.get(LOGIN_CHALLENGE_COOKIE),
        body.required,
        cipher=cipher,
        ttl_hours=settings.session_ttl_hours,
        mfa_required=settings.mfa_required,
    )
    return answer_sign_in(response, settings, result)


def answer_sign_in(
    response: Response, settings: Settings, result: LoginResult | ChallengeIssued
) -> LoginResponse:
    """Set the cookie that fits the outcome of a password step and build its answer."""
    # A challenge never sets the session cookie: only a later step can.
    if isinstance(result, ChallengeIssued):
        response.set_cookie(
            value=result.token,
            max_age=result.max_age_seconds,
            **challenge_cookie_attributes(settings),  # pyright: ignore[reportArgumentType]
        )
        if result.purpose == "password":
            return NewPasswordResponse()
        if result.purpose == "mfa_choice":
            return MfaChoiceResponse()
        if result.secret is None or result.qr_data_uri is None:
            return MfaCodeResponse()
        return MfaSetupResponse(secret=result.secret, qr_data_uri=result.qr_data_uri)
    start_session(response, settings, result.token)
    return SignedInResponse(me=result.me)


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
