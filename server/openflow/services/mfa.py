"""Second step of sign-in: turn a login challenge and a code into a session."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit, error_catalog
from openflow.core.authz import load_principal
from openflow.core.db import set_org_context
from openflow.core.errors import AppError
from openflow.core.mfa_secrets import (
    SecretCipher,
    hash_recovery_code,
    matched_time_step,
    new_recovery_codes,
)
from openflow.core.security import hash_token
from openflow.repositories import login_challenges as challenges_repository
from openflow.repositories import mfa as mfa_repository
from openflow.services.auth import LoginResult, open_session


@dataclass(frozen=True)
class SetupResult:
    """The session a confirmed setup opens and the recovery codes, shown only once."""

    login: LoginResult
    recovery_codes: list[str]


def challenge_invalid() -> AppError:
    """The one answer for a challenge that is missing, used, expired, replaced or misused."""
    return AppError(error_catalog.AUTH_LOGIN_CHALLENGE_INVALID)


async def resolve_challenge(
    session: AsyncSession, token: str | None, purpose: str
) -> tuple[challenges_repository.Challenge, bytes]:
    """Find the live challenge for this route, bind its tenant and return it with its hash."""
    if not token:
        raise challenge_invalid()
    token_hash = hash_token(token)
    challenge = await challenges_repository.resolve(session, token_hash)
    # A challenge only fits its own route: a setup cannot stand in for a code, or the reverse.
    if challenge is None or challenge.purpose != purpose:
        raise challenge_invalid()
    await set_org_context(session, challenge.org_id)
    return challenge, token_hash


async def verify_code(
    session: AsyncSession,
    token: str | None,
    code: str,
    *,
    cipher: SecretCipher,
    ttl_hours: int,
) -> LoginResult | AppError:
    """Open a session for a correct code.

    A wrong code is RETURNED, not raised: the caller answers with it and the transaction
    commits, so whatever a later task records about the guess survives. Errors where
    nothing has to be kept are raised.
    """
    challenge, token_hash = await resolve_challenge(session, token, "code")
    user_id = challenge.user_id
    # The lock serializes simultaneous requests; the second one sees the first one's result.
    credential = await mfa_repository.lock_credential(session, user_id)
    if credential is None:
        raise challenge_invalid()
    # Read again after the lock: a double click whose first request won finds no challenge,
    # which is not a wrong guess.
    if await challenges_repository.lock_live(session, token_hash) is None:
        raise challenge_invalid()
    secret = cipher.decrypt(user_id, credential.secret)
    time_step = matched_time_step(secret, code)
    # A time step is accepted once: one that is not newer than the last is a replay.
    if time_step is None or time_step <= credential.last_time_step:
        return AppError(error_catalog.AUTH_MFA_INVALID_CODE)
    await challenges_repository.consume(session, token_hash)
    await mfa_repository.store_time_step(session, user_id, time_step)
    principal = await load_principal(session, user_id, challenge.org_id)
    return await open_session(session, principal, ttl_hours=ttl_hours, second_factor="totp")


async def confirm_setup(
    session: AsyncSession,
    token: str | None,
    code: str,
    *,
    cipher: SecretCipher,
    ttl_hours: int,
) -> SetupResult | AppError:
    """Turn on the authenticator when the code matches the secret shown at sign-in.

    Like verify_code, a wrong code is returned. Wrong codes are not counted here: the
    secret is on the person's own screen, so there is nothing to guess.
    """
    challenge, token_hash = await resolve_challenge(session, token, "setup")
    user_id = challenge.user_id
    # The challenge row is the lock: a simultaneous second confirmation waits for it and
    # then finds the challenge gone.
    locked = await challenges_repository.lock_live(session, token_hash)
    if locked is None or locked.pending_secret is None:
        raise challenge_invalid()
    # An existing authenticator is never replaced from the sign-in page.
    if await mfa_repository.has_credential(session, user_id):
        raise challenge_invalid()
    secret = cipher.decrypt(user_id, locked.pending_secret)
    time_step = matched_time_step(secret, code)
    if time_step is None:
        return AppError(error_catalog.AUTH_MFA_INVALID_CODE)
    await challenges_repository.consume(session, token_hash)
    await mfa_repository.insert_credential(
        session,
        org_id=challenge.org_id,
        user_id=user_id,
        secret=locked.pending_secret,
        last_time_step=time_step,
    )
    recovery_codes = new_recovery_codes()
    await mfa_repository.insert_recovery_codes(
        session,
        org_id=challenge.org_id,
        user_id=user_id,
        code_hashes=[hash_recovery_code(recovery_code) for recovery_code in recovery_codes],
    )
    await record_enabled(session, challenge.org_id, user_id)
    principal = await load_principal(session, user_id, challenge.org_id)
    login = await open_session(session, principal, ttl_hours=ttl_hours, second_factor="totp")
    return SetupResult(login, recovery_codes)


async def record_enabled(session: AsyncSession, org_id: UUID, user_id: UUID) -> None:
    """Audit that the user turned on an authenticator (no secret, no code)."""
    await audit.record(
        session,
        org_id=org_id,
        actor_id=user_id,
        action="auth.mfa_enabled",
        entity_type="user",
        entity_id=user_id,
    )
