"""Second step of sign-in: confirm a new authenticator, or enter a code."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from openflow.api.routers.auth import app_settings, secret_cipher, start_session
from openflow.core.authz import public_route
from openflow.core.config import Settings
from openflow.core.db import DbSession
from openflow.core.errors import AppError, respond
from openflow.core.mfa_secrets import SecretCipher
from openflow.core.security import LOGIN_CHALLENGE_COOKIE
from openflow.schemas.auth import CodeRequest, MeResponse, SetupResponse
from openflow.services import mfa as mfa_service

router = APIRouter(prefix="/auth/mfa", tags=["auth"])


# These routes are public for the coverage test: nobody is signed in yet, and each one
# checks the login challenge cookie itself. A wrong code is answered with respond() instead
# of being raised, so the transaction commits and keeps whatever the service recorded.
@router.post("/setup", dependencies=[Depends(public_route())], response_model=SetupResponse)
async def setup(
    body: CodeRequest,
    request: Request,
    response: Response,
    session: DbSession,
    settings: Annotated[Settings, Depends(app_settings)],
    cipher: Annotated[SecretCipher, Depends(secret_cipher)],
) -> SetupResponse | Response:
    """Confirm the new authenticator with its first code and sign in."""
    result = await mfa_service.confirm_setup(
        session,
        request.cookies.get(LOGIN_CHALLENGE_COOKIE),
        body.code,
        cipher=cipher,
        ttl_hours=settings.session_ttl_hours,
    )
    if isinstance(result, AppError):
        return respond(request.scope, result)
    start_session(response, settings, result.login)
    return SetupResponse(me=result.login.me, recovery_codes=result.recovery_codes)


@router.post("/verify", dependencies=[Depends(public_route())], response_model=MeResponse)
async def verify(
    body: CodeRequest,
    request: Request,
    response: Response,
    session: DbSession,
    settings: Annotated[Settings, Depends(app_settings)],
    cipher: Annotated[SecretCipher, Depends(secret_cipher)],
) -> MeResponse | Response:
    """Check an authenticator code against the login challenge and sign in."""
    result = await mfa_service.verify_code(
        session,
        request.cookies.get(LOGIN_CHALLENGE_COOKIE),
        body.code,
        cipher=cipher,
        ttl_hours=settings.session_ttl_hours,
    )
    if isinstance(result, AppError):
        return respond(request.scope, result)
    start_session(response, settings, result)
    return result.me
