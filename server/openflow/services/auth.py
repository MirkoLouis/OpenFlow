"""Login, logout and "who am I" business logic."""

import secrets
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from openflow.core import audit, error_catalog
from openflow.core.authz import Principal, load_principal
from openflow.core.db import set_org_context
from openflow.core.errors import AppError
from openflow.core.mfa_secrets import SecretCipher
from openflow.core.rate_limit import LoginRateLimiter
from openflow.core.security import hash_password, hash_token, verify_password
from openflow.repositories import mfa as mfa_repository
from openflow.repositories import orgs as orgs_repository
from openflow.repositories import sessions as sessions_repository
from openflow.repositories import users as users_repository
from openflow.schemas.auth import MeResponse, OrgOut, UserOut
from openflow.services import login_challenge
from openflow.services.login_challenge import TOKEN_BYTES, ChallengeIssued

# Which second factor opened a session; recorded in the audit trail.
SecondFactor = Literal["none", "totp", "recovery_code"]


@dataclass(frozen=True)
class LoginResult:
    """The raw session token (for the cookie) and the logged-in user's summary."""

    token: str
    me: MeResponse


# Computed once at import (not in the first unknown-username request); verified against when the
# username is unknown so that response timing matches a real user.
DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(16))


def verify_or_dummy(password_hash: str | None, password: str) -> bool:
    """Verify against the user's hash, or against the dummy hash (always False) when unknown."""
    if password_hash is None:
        verify_password(DUMMY_PASSWORD_HASH, password)
        return False
    return verify_password(password_hash, password)


def failure_keys(username: str, client_ip: str) -> list[str]:
    """Rate limiter keys for one attempt: normalized username and client address."""
    return [f"user:{username.strip().lower()}", f"ip:{client_ip}"]


def reserve_attempt(limiter: LoginRateLimiter, keys: list[str]) -> None:
    """Count one password attempt on every key, or raise auth.too_many_attempts when blocked.

    Check and reservation are one synchronous step, so concurrent attempts cannot all pass.
    """
    if not limiter.try_acquire(keys):
        raise AppError(
            error_catalog.AUTH_TOO_MANY_ATTEMPTS,
            headers={"Retry-After": str(limiter.retry_after(keys))},
        )


async def build_me(session: AsyncSession, principal: Principal) -> MeResponse:
    """Assemble the MeResponse for a principal (the tenant context must already be set)."""
    profile = await users_repository.get_profile(session, principal.user_id)
    org = await orgs_repository.get_org(session, principal.org_id)
    return MeResponse(
        user=UserOut(id=profile.id, username=profile.username, display_name=profile.display_name),
        org=OrgOut(id=org.id, name=org.name, slug=org.slug),
        roles=sorted(principal.role_keys),
        permissions=dict(principal.grants),
    )


async def open_session(
    session: AsyncSession, principal: Principal, *, ttl_hours: int, second_factor: SecondFactor
) -> LoginResult:
    """Create the session (verified unless no second factor was used) and audit the login."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    await sessions_repository.insert_session(
        session,
        org_id=principal.org_id,
        user_id=principal.user_id,
        token_hash=hash_token(token),
        ttl_hours=ttl_hours,
        mfa_verified=second_factor != "none",
    )
    await audit.record(
        session,
        org_id=principal.org_id,
        actor_id=principal.user_id,
        action="auth.login",
        entity_type="user",
        entity_id=principal.user_id,
        data={"second_factor": second_factor},
    )
    return LoginResult(token=token, me=await build_me(session, principal))


async def start_second_step(
    session: AsyncSession,
    principal: Principal,
    *,
    mfa_required: bool,
    cipher: SecretCipher,
    ttl_hours: int,
) -> LoginResult | ChallengeIssued:
    """After a correct password: a session, or the challenge that leads to one."""
    # An account with an authenticator is always asked for a code, whatever the setting.
    if await mfa_repository.has_credential(session, principal.user_id):
        return await login_challenge.issue_code_challenge(
            session, org_id=principal.org_id, user_id=principal.user_id
        )
    # Where MFA is not enforced there is nothing to decide, and the question waits.
    if (
        mfa_required
        and (await users_repository.get_mfa_settings(session, principal.user_id)).choice_pending
    ):
        return await login_challenge.issue_choice_challenge(
            session, org_id=principal.org_id, user_id=principal.user_id
        )
    if mfa_required and principal.requires_mfa():
        profile = await users_repository.get_profile(session, principal.user_id)
        return await login_challenge.issue_setup_challenge(
            session,
            org_id=principal.org_id,
            user_id=principal.user_id,
            username=profile.username,
            cipher=cipher,
        )
    return await open_session(session, principal, ttl_hours=ttl_hours, second_factor="none")


async def login(
    session: AsyncSession,
    limiter: LoginRateLimiter,
    *,
    username: str,
    password: str,
    client_ip: str,
    ttl_hours: int,
    mfa_required: bool,
    cipher: SecretCipher,
) -> LoginResult | ChallengeIssued:
    """Check credentials (rate limited, uniform failure), then open a session or a challenge.

    A temporary password never opens a session: it leads to choosing the user's own.
    """
    keys = failure_keys(username, client_ip)
    # Before any await: a blocked caller learns nothing about the password.
    reserve_attempt(limiter, keys)
    candidate = await users_repository.find_login_candidate(session, username)
    password_ok = await run_in_threadpool(
        verify_or_dummy, None if candidate is None else candidate.password_hash, password
    )
    if candidate is None or not password_ok or not candidate.is_active:
        # The reservation made by try_acquire stands as the recorded failure.
        raise AppError(error_catalog.AUTH_INVALID_CREDENTIALS)
    await set_org_context(session, candidate.org_id)
    # The check above took a while and held no lock: read again, and keep the row until commit.
    current = await users_repository.lock_login(session, candidate.id)
    if (
        current is None
        or current.password_hash != candidate.password_hash
        or not current.is_active
        or current.password_expired
    ):
        raise AppError(error_catalog.AUTH_INVALID_CREDENTIALS)
    limiter.reset(keys)
    if current.password_temporary:
        return await login_challenge.issue_password_challenge(
            session, org_id=current.org_id, user_id=current.id
        )
    principal = await load_principal(session, candidate.id, candidate.org_id)
    return await start_second_step(
        session, principal, mfa_required=mfa_required, cipher=cipher, ttl_hours=ttl_hours
    )


async def logout(session: AsyncSession, token: str | None) -> None:
    """Delete the session behind the token and audit it; unknown or missing tokens are a no-op."""
    if not token:
        return
    token_hash = hash_token(token)
    resolved = await sessions_repository.resolve_session(session, token_hash)
    if resolved is None:
        return
    # A password-only session resolves too, so it can always be ended.
    await set_org_context(session, resolved.org_id)
    await sessions_repository.delete_session(session, token_hash)
    await audit.record(
        session,
        org_id=resolved.org_id,
        actor_id=resolved.user_id,
        action="auth.logout",
        entity_type="user",
        entity_id=resolved.user_id,
    )
