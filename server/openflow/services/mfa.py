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
    normalize_code,
)
from openflow.core.security import hash_token
from openflow.repositories import login_challenges as challenges_repository
from openflow.repositories import mfa as mfa_repository
from openflow.repositories import sessions as sessions_repository
from openflow.repositories import users as users_repository
from openflow.services.auth import LoginResult, SecondFactor, open_session

# Five wrong guesses in a row lock; each further five double the lock, up to an hour.
LOCK_EVERY = 5
FIRST_LOCK_MINUTES = 5
MAX_LOCK_MINUTES = 60
TOTP_DIGITS = 6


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
    """Open a session for a correct TOTP or recovery code.

    A wrong code is RETURNED, not raised: the caller answers with it and the transaction
    commits, so the count, the lock and their audit rows survive. Errors where nothing
    has to be kept (gone challenge, lock, unreadable secret) are raised.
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
    checked = await check_second_factor(
        session,
        org_id=challenge.org_id,
        user_id=user_id,
        credential=credential,
        code=code,
        cipher=cipher,
    )
    if isinstance(checked, AppError):
        return checked
    await challenges_repository.consume(session, token_hash)
    principal = await load_principal(session, user_id, challenge.org_id)
    return await open_session(session, principal, ttl_hours=ttl_hours, second_factor=checked)


async def check_second_factor(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    credential: mfa_repository.Credential,
    code: str,
    cipher: SecretCipher,
) -> SecondFactor | AppError:
    """Accept a TOTP or recovery code against the user's locked credential and use it up.

    A wrong code is counted and RETURNED, so the caller can commit the count; a lock and an
    unreadable secret are raised.
    """
    # While locked nothing is compared, counted, consumed or audited. Raised, so nothing at all
    # is written; a login challenge stays for after the lock.
    if credential.locked_seconds_left is not None:
        raise AppError(
            error_catalog.AUTH_MFA_LOCKED,
            headers={"Retry-After": str(credential.locked_seconds_left)},
        )
    # An unreadable secret (wrong key) raises before any guess is counted: it is not one.
    secret = cipher.decrypt(user_id, credential.secret)
    cleaned = normalize_code(code)
    if is_totp_shaped(cleaned):
        return await check_totp(session, org_id, user_id, credential, secret, code)
    return await check_recovery_code(session, org_id, user_id, credential, cleaned)


def is_totp_shaped(cleaned: str) -> bool:
    """Six ASCII digits are a TOTP code; anything else is tried as a recovery code."""
    return len(cleaned) == TOTP_DIGITS and cleaned.isascii() and cleaned.isdigit()


def lock_minutes_after(failed_attempts: int) -> int | None:
    """Minutes of lock the given wrong-guess count starts, None between multiples of five."""
    if failed_attempts % LOCK_EVERY != 0:
        return None
    return min(FIRST_LOCK_MINUTES * 2 ** (failed_attempts // LOCK_EVERY - 1), MAX_LOCK_MINUTES)


async def check_totp(
    session: AsyncSession,
    org_id: UUID,
    user_id: UUID,
    credential: mfa_repository.Credential,
    secret: str,
    code: str,
) -> SecondFactor | AppError:
    """Check an authenticator code; a replayed time step is a wrong code."""
    time_step = matched_time_step(secret, code)
    # A time step is accepted once: one that is not newer than the last is a replay.
    if time_step is None or time_step <= credential.last_time_step:
        return await count_wrong_code(session, org_id, user_id, credential)
    # Also clears the wrong guesses and the lock.
    await mfa_repository.store_time_step(session, user_id, time_step)
    return "totp"


async def check_recovery_code(
    session: AsyncSession,
    org_id: UUID,
    user_id: UUID,
    credential: mfa_repository.Credential,
    cleaned: str,
) -> SecondFactor | AppError:
    """Spend a recovery code of this user; the time step is left alone."""
    spent = await mfa_repository.spend_recovery_code(session, user_id, hash_recovery_code(cleaned))
    if not spent:
        return await count_wrong_code(session, org_id, user_id, credential)
    await mfa_repository.clear_failures(session, user_id)
    codes_left = await mfa_repository.count_unused_recovery_codes(session, user_id)
    await audit.record(
        session,
        org_id=org_id,
        actor_id=user_id,
        action="auth.recovery_code_used",
        entity_type="user",
        entity_id=user_id,
        data={"codes_left": codes_left},
    )
    return "recovery_code"


async def count_wrong_code(
    session: AsyncSession, org_id: UUID, user_id: UUID, credential: mfa_repository.Credential
) -> AppError:
    """Count a wrong guess, start a lock when it is due, audit it and return the 401."""
    failed_attempts = credential.failed_attempts + 1
    lock_minutes = lock_minutes_after(failed_attempts)
    await mfa_repository.record_failure(
        session, user_id, failed_attempts=failed_attempts, lock_minutes=lock_minutes
    )
    await audit.record(
        session,
        org_id=org_id,
        actor_id=user_id,
        action="auth.mfa_failed",
        entity_type="user",
        entity_id=user_id,
        data={"failed_attempts": failed_attempts},
    )
    if lock_minutes is not None:
        await audit.record(
            session,
            org_id=org_id,
            actor_id=user_id,
            action="auth.mfa_locked",
            entity_type="user",
            entity_id=user_id,
            data={"lock_minutes": lock_minutes},
        )
    # Returned, not raised: the request must commit what was just stored.
    return AppError(error_catalog.AUTH_MFA_INVALID_CODE)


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


async def reset(session: AsyncSession, username: str) -> None:
    """Remove a user's authenticator, recovery codes, challenge and sessions, and audit it.

    Runs as the owner role from the command line, so it never needs the encryption key. An
    inactive user is reset too: a later reactivation must not bring the old authenticator
    back. The caller commits, which makes the deletes and the audit row one transaction.
    """
    # Same match as at sign-in: the column is case-insensitive; stray spaces are dropped.
    candidate = await users_repository.find_login_candidate(session, username.strip())
    if candidate is None:
        raise AppError(error_catalog.AUTH_USER_NOT_FOUND)
    user_id = candidate.id
    await set_org_context(session, candidate.org_id)
    # The row lock comes first, as in verify_code: a /verify that holds it finishes and its
    # session is deleted below; one that waits finds the credential gone. Taking the challenge
    # first would deadlock with a /verify that holds the credential and then consumes it.
    await mfa_repository.lock_credential(session, user_id)
    # Deleting the challenge waits for a /setup that already holds it, so the credential
    # and session that /setup creates exist before the deletes below look for them.
    await challenges_repository.delete_for_user(session, user_id)
    await mfa_repository.delete_recovery_codes(session, user_id)
    await mfa_repository.delete_credential(session, user_id)
    await sessions_repository.delete_sessions_of_user(session, user_id)
    await audit.record(
        session,
        org_id=candidate.org_id,
        actor_id=None,
        action="auth.mfa_reset",
        entity_type="user",
        entity_id=user_id,
        data={"via": "cli"},
    )
