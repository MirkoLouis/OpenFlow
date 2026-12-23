"""Step-up authentication: a signed-in user proves their password again before a change."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from openflow.core import error_catalog
from openflow.core.errors import AppError
from openflow.core.rate_limit import LoginRateLimiter
from openflow.repositories import users as users_repository
from openflow.services.auth import failure_keys, reserve_attempt, verify_or_dummy


@dataclass(frozen=True)
class PasswordCheck:
    """A typed password with what limits guessing it."""

    password: str
    client_ip: str
    limiter: LoginRateLimiter


async def prove_password(session: AsyncSession, user_id: UUID, check: PasswordCheck) -> str:
    """Check the user's password under the sign-in limits and return their username."""
    profile = await users_repository.get_profile(session, user_id)
    # The same keys as at sign-in, so this gives no extra guesses.
    keys = failure_keys(profile.username, check.client_ip)
    reserve_attempt(check.limiter, keys)
    candidate = await users_repository.find_login_candidate(session, profile.username)
    password_hash = None if candidate is None else candidate.password_hash
    if not await run_in_threadpool(verify_or_dummy, password_hash, check.password):
        raise AppError(error_catalog.AUTH_INVALID_CREDENTIALS)
    check.limiter.reset(keys)
    return profile.username
