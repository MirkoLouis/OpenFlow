"""The sign-in step that replaces a temporary password by the user's own."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from openflow.core import audit, error_catalog
from openflow.core.authz import load_principal
from openflow.core.errors import AppError
from openflow.core.mfa_secrets import SecretCipher
from openflow.core.rate_limit import LoginRateLimiter
from openflow.core.security import hash_password, verify_password
from openflow.repositories import login_challenges as challenges_repository
from openflow.repositories import sessions as sessions_repository
from openflow.repositories import users as users_repository
from openflow.services.auth import LoginResult, reserve_attempt, start_second_step
from openflow.services.login_challenge import (
    ChallengeIssued,
    challenge_invalid,
    resolve_challenge,
)


def attempt_keys(user_id: UUID) -> list[str]:
    """Rate limiter keys of this step: apart from sign-in, so neither blocks or clears the other."""
    return [f"new-password:{user_id}"]


async def choose_password(
    session: AsyncSession,
    limiter: LoginRateLimiter,
    token: str | None,
    new_password: str,
    *,
    cipher: SecretCipher,
    ttl_hours: int,
    mfa_required: bool,
) -> LoginResult | ChallengeIssued:
    """Store the chosen password, then go on as a sign-in with a right password does.

    Every error is raised before anything is written, so the challenge stays usable.
    """
    challenge, token_hash = await resolve_challenge(session, token, "password")
    user_id = challenge.user_id
    keys = attempt_keys(user_id)
    # Every try costs two slow hashes: a blocked one waits for no lock and pays for neither.
    reserve_attempt(limiter, keys)
    # Lock order: user, then challenge. Both are read again after the user's lock, so a second
    # request or a new temporary password that committed meanwhile is seen.
    user = await users_repository.lock_user(session, user_id)
    if user is None or not user.password_temporary:
        raise challenge_invalid()
    if await challenges_repository.lock_live(session, token_hash) is None:
        raise challenge_invalid()
    if user.password_expired:
        raise AppError(error_catalog.AUTH_INVALID_CREDENTIALS)
    if await run_in_threadpool(verify_password, user.password_hash, new_password):
        raise AppError(error_catalog.USER_PASSWORD_UNCHANGED)
    password_hash = await run_in_threadpool(hash_password, new_password)
    await users_repository.set_password(session, user_id, password_hash, valid_days=None)
    await challenges_repository.consume(session, token_hash)
    await sessions_repository.delete_sessions_of_user(session, user_id)
    await audit.record(
        session,
        org_id=challenge.org_id,
        actor_id=user_id,
        action="auth.password_changed",
        entity_type="user",
        entity_id=user_id,
    )
    limiter.reset(keys)
    principal = await load_principal(session, user_id, challenge.org_id)
    return await start_second_step(
        session, principal, mfa_required=mfa_required, cipher=cipher, ttl_hours=ttl_hours
    )
