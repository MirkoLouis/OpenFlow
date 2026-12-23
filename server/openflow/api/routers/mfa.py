"""Multi-factor sign-in: the second step at sign-in, and the account page."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from openflow.api.routers.auth import (
    app_settings,
    client_address,
    login_rate_limiter,
    secret_cipher,
    start_session,
)
from openflow.core.authz import Principal, authenticated, public_route
from openflow.core.config import Settings
from openflow.core.db import DbSession
from openflow.core.errors import AppError, respond
from openflow.core.mfa_secrets import SecretCipher
from openflow.core.rate_limit import LoginRateLimiter
from openflow.core.security import LOGIN_CHALLENGE_COOKIE, SESSION_COOKIE
from openflow.schemas.auth import (
    CodeRequest,
    EnrollmentRequest,
    EnrollmentResponse,
    MeResponse,
    MfaStatusResponse,
    RecoveryCodesResponse,
    SetupResponse,
    StepUpRequest,
)
from openflow.services import mfa as mfa_service
from openflow.services import mfa_account
from openflow.services.mfa_account import Account
from openflow.services.step_up import PasswordCheck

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
    start_session(response, settings, result.login.token)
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
    start_session(response, settings, result.token)
    return result.me


# --- the account page: a signed-in user, always about their own account ---


def current_account(
    request: Request,
    principal: Annotated[Principal, Depends(authenticated())],
    settings: Annotated[Settings, Depends(app_settings)],
) -> Account:
    """The signed-in user with the session behind the cookie."""
    # authenticated() has already resolved a session from this cookie.
    token = request.cookies[SESSION_COOKIE]
    return mfa_account.account_for(principal, token, mfa_required=settings.mfa_required)


CurrentAccount = Annotated[Account, Depends(current_account)]


@router.get("")
async def status(session: DbSession, account: CurrentAccount) -> MfaStatusResponse:
    """Whether MFA is on, whether it must be, and how many recovery codes are left."""
    found = await mfa_account.status(session, account)
    return MfaStatusResponse(
        enabled=found.enabled,
        required=found.required,
        recovery_codes_left=found.recovery_codes_left,
    )


@router.post("/enrollment", response_model=EnrollmentResponse)
async def start_enrollment(
    body: EnrollmentRequest,
    request: Request,
    session: DbSession,
    account: CurrentAccount,
    limiter: Annotated[LoginRateLimiter, Depends(login_rate_limiter)],
    cipher: Annotated[SecretCipher, Depends(secret_cipher)],
) -> EnrollmentResponse | Response:
    """Start turning MFA on or replacing the authenticator."""
    check = PasswordCheck(body.password, client_address(request), limiter)
    result = await mfa_account.start_enrollment(session, account, check, body.code, cipher)
    if isinstance(result, AppError):
        return respond(request.scope, result)
    return EnrollmentResponse(secret=result.secret, qr_data_uri=result.qr_data_uri)


@router.post("/enrollment/confirm", response_model=RecoveryCodesResponse)
async def confirm_enrollment(
    body: CodeRequest,
    request: Request,
    response: Response,
    session: DbSession,
    account: CurrentAccount,
    settings: Annotated[Settings, Depends(app_settings)],
    cipher: Annotated[SecretCipher, Depends(secret_cipher)],
) -> RecoveryCodesResponse | Response:
    """Confirm the new authenticator with its first code."""
    result = await mfa_account.confirm_enrollment(session, account, body.code, cipher)
    if isinstance(result, AppError):
        return respond(request.scope, result)
    start_session(response, settings, result.token)
    return RecoveryCodesResponse(recovery_codes=result.recovery_codes)


@router.post("/recovery-codes", response_model=RecoveryCodesResponse)
async def create_recovery_codes(
    body: StepUpRequest,
    request: Request,
    response: Response,
    session: DbSession,
    account: CurrentAccount,
    settings: Annotated[Settings, Depends(app_settings)],
    limiter: Annotated[LoginRateLimiter, Depends(login_rate_limiter)],
    cipher: Annotated[SecretCipher, Depends(secret_cipher)],
) -> RecoveryCodesResponse | Response:
    """Replace all recovery codes by new ones."""
    check = PasswordCheck(body.password, client_address(request), limiter)
    result = await mfa_account.create_recovery_codes(session, account, check, body.code, cipher)
    if isinstance(result, AppError):
        return respond(request.scope, result)
    start_session(response, settings, result.token)
    return RecoveryCodesResponse(recovery_codes=result.recovery_codes)


@router.post("/disable", status_code=204, response_model=None)
async def disable(
    body: StepUpRequest,
    request: Request,
    response: Response,
    session: DbSession,
    account: CurrentAccount,
    settings: Annotated[Settings, Depends(app_settings)],
    limiter: Annotated[LoginRateLimiter, Depends(login_rate_limiter)],
    cipher: Annotated[SecretCipher, Depends(secret_cipher)],
) -> Response | None:
    """Turn MFA off, unless the user's role needs it."""
    check = PasswordCheck(body.password, client_address(request), limiter)
    result = await mfa_account.turn_off(session, account, check, body.code, cipher)
    if isinstance(result, AppError):
        return respond(request.scope, result)
    start_session(response, settings, result)
    return None
