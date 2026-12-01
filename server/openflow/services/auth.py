"""Login, logout and "who am I" business logic."""

import secrets
from dataclasses import dataclass
from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from openflow.core import audit
from openflow.core.authz import Principal, load_principal
from openflow.core.db import set_org_context
from openflow.core.errors import TooManyRequests, Unauthorized
from openflow.core.rate_limit import LoginRateLimiter
from openflow.core.security import hash_password, hash_token, verify_password
from openflow.repositories import orgs as orgs_repository
from openflow.repositories import sessions as sessions_repository
from openflow.repositories import users as users_repository
from openflow.schemas.auth import MeResponse, OrgOut, UserOut

# 32 random bytes, URL-safe encoded (43 characters).
TOKEN_BYTES = 32


@dataclass(frozen=True)
class LoginResult:
    """The raw session token (for the cookie) and the logged-in user's summary."""

    token: str
    me: MeResponse


@lru_cache
def dummy_password_hash() -> str:
    """An argon2 hash computed once, verified against when the email is unknown (uniform timing)."""
    return hash_password(secrets.token_urlsafe(16))


def verify_or_dummy(password_hash: str | None, password: str) -> bool:
    """Verify against the user's hash, or against the dummy hash (always False) when unknown."""
    if password_hash is None:
        verify_password(dummy_password_hash(), password)
        return False
    return verify_password(password_hash, password)


def failure_keys(email: str, client_ip: str) -> list[str]:
    """Rate limiter keys for one attempt: normalized email and client address."""
    return [f"email:{email.strip().lower()}", f"ip:{client_ip}"]


async def build_me(session: AsyncSession, principal: Principal) -> MeResponse:
    """Assemble the MeResponse for a principal (the tenant context must already be set)."""
    profile = await users_repository.get_profile(session, principal.user_id)
    org = await orgs_repository.get_org(session, principal.org_id)
    return MeResponse(
        user=UserOut(id=profile.id, email=profile.email, display_name=profile.display_name),
        org=OrgOut(id=org.id, name=org.name, slug=org.slug),
        roles=sorted(principal.role_keys),
        permissions=dict(principal.grants),
    )


async def login(
    session: AsyncSession,
    limiter: LoginRateLimiter,
    *,
    email: str,
    password: str,
    client_ip: str,
    ttl_hours: int,
) -> LoginResult:
    """Check credentials (rate limited, uniform failure), open a session and audit it."""
    keys = failure_keys(email, client_ip)
    # Checked before verifying, so a blocked caller learns nothing about the password.
    if limiter.is_blocked(keys):
        raise TooManyRequests("Too many failed attempts, try again later", code="too_many_attempts")
    candidate = await users_repository.find_login_candidate(session, email)
    password_ok = await run_in_threadpool(
        verify_or_dummy, None if candidate is None else candidate.password_hash, password
    )
    if candidate is None or not password_ok or not candidate.is_active:
        limiter.record_failure(keys)
        raise Unauthorized("Invalid email or password", code="invalid_credentials")
    limiter.reset(keys)
    token = secrets.token_urlsafe(TOKEN_BYTES)
    principal = await load_principal(session, candidate.id, candidate.org_id)
    await sessions_repository.insert_session(
        session,
        org_id=candidate.org_id,
        user_id=candidate.id,
        token_hash=hash_token(token),
        ttl_hours=ttl_hours,
    )
    await audit.record(
        session,
        org_id=candidate.org_id,
        actor_id=candidate.id,
        action="auth.login",
        entity_type="user",
        entity_id=candidate.id,
    )
    return LoginResult(token=token, me=await build_me(session, principal))


async def logout(session: AsyncSession, token: str | None) -> None:
    """Delete the session behind the token and audit it; unknown or missing tokens are a no-op."""
    if not token:
        return
    token_hash = hash_token(token)
    resolved = await sessions_repository.resolve_session(session, token_hash)
    if resolved is None:
        return
    user_id, org_id = resolved
    await set_org_context(session, org_id)
    await sessions_repository.delete_session(session, token_hash)
    await audit.record(
        session,
        org_id=org_id,
        actor_id=user_id,
        action="auth.logout",
        entity_type="user",
        entity_id=user_id,
    )
