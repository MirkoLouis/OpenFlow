"""The account page: a signed-in user manages their own authenticator and recovery codes.

Every change proves the password, and a code when there is an authenticator to take it from.
Every finished change ends the user's other sessions and gives this one a new token.
"""

import secrets
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from openflow.core import audit, error_catalog
from openflow.core.authz import Principal, not_authenticated
from openflow.core.errors import AppError
from openflow.core.mfa_policy import grants_require_mfa
from openflow.core.mfa_secrets import (
    SecretCipher,
    hash_recovery_code,
    matched_time_step,
    new_recovery_codes,
    new_totp_secret,
    qr_data_uri,
)
from openflow.core.rate_limit import LoginRateLimiter
from openflow.core.security import hash_token
from openflow.repositories import login_challenges as challenges_repository
from openflow.repositories import mfa as mfa_repository
from openflow.repositories import sessions as sessions_repository
from openflow.repositories import users as users_repository
from openflow.services.auth import (
    SecondFactor,
    failure_keys,
    reserve_attempt,
    verify_or_dummy,
)
from openflow.services.login_challenge import SETUP_LIFETIME_MINUTES, TOKEN_BYTES
from openflow.services.mfa import check_second_factor, record_enabled

# Enough for typing mistakes, far too few to guess a code.
MAX_SETUP_FAILURES = 10


@dataclass(frozen=True)
class Account:
    """The signed-in user, the session in use and whether this user must have MFA."""

    principal: Principal
    token_hash: bytes
    mfa_required: bool


@dataclass(frozen=True)
class PasswordCheck:
    """A typed password with what limits guessing it."""

    password: str
    client_ip: str
    limiter: LoginRateLimiter


@dataclass(frozen=True)
class MfaStatus:
    """What the account page shows."""

    enabled: bool
    required: bool
    recovery_codes_left: int


@dataclass(frozen=True)
class Enrollment:
    """A new, unconfirmed authenticator: the key and the same as a QR code."""

    secret: str
    qr_data_uri: str


@dataclass(frozen=True)
class NewCodes:
    """The session's new token and fresh recovery codes, shown only once."""

    token: str
    recovery_codes: list[str]


def account_for(principal: Principal, token: str, *, mfa_required: bool) -> Account:
    """Build the Account; mfa_required is the setting, which only binds privileged users."""
    required = mfa_required and grants_require_mfa(principal.grants)
    return Account(principal, hash_token(token), required)


async def status(session: AsyncSession, account: Account) -> MfaStatus:
    """Whether MFA is on, whether it must be, and how many recovery codes are left."""
    user_id = account.principal.user_id
    return MfaStatus(
        enabled=await mfa_repository.has_credential(session, user_id),
        required=account.mfa_required,
        recovery_codes_left=await mfa_repository.count_unused_recovery_codes(session, user_id),
    )


async def start_enrollment(
    session: AsyncSession,
    account: Account,
    check: PasswordCheck,
    code: str | None,
    cipher: SecretCipher,
) -> Enrollment | AppError:
    """Keep a new secret on this session until a code confirms it; nothing changes yet."""
    user_id = account.principal.user_id
    username = await prove_password(session, account, check)
    credential = await mfa_repository.lock_credential(session, user_id)
    # Replacing needs a code from the authenticator in use; turning on has none to ask for.
    if credential is not None:
        proven = await prove_code(session, account, credential, code, cipher)
        if isinstance(proven, AppError):
            return proven
    secret = new_totp_secret()
    await sessions_repository.store_pending_setup(
        session,
        account.token_hash,
        secret=cipher.encrypt(user_id, secret),
        replaces=credential is not None,
        lifetime_minutes=SETUP_LIFETIME_MINUTES,
    )
    return Enrollment(secret, qr_data_uri(secret, username))


async def confirm_enrollment(
    session: AsyncSession, account: Account, code: str, cipher: SecretCipher
) -> NewCodes | AppError:
    """Turn on or replace the authenticator once the new one shows a right code.

    Wrong codes do not count towards the sign-in lock, but too many end this setup: whoever
    holds a stolen session never saw the new secret and could only guess.
    """
    org_id, user_id = account.principal.org_id, account.principal.user_id
    pending = await sessions_repository.lock_pending_setup(session, account.token_hash)
    if pending is None:
        raise AppError(error_catalog.AUTH_MFA_ENROLLMENT_EXPIRED)
    time_step = matched_time_step(cipher.decrypt(user_id, pending.secret), code)
    if time_step is None:
        return await refuse_setup_code(session, account, pending)
    enabled = await lock_mfa(session, account) is not None
    # What the start proved must still fit: a setup started without a code never replaces an
    # authenticator that has appeared since.
    if pending.replaces != enabled:
        raise AppError(error_catalog.AUTH_MFA_ENROLLMENT_EXPIRED)
    if enabled:
        await mfa_repository.replace_secret(
            session, user_id, secret=pending.secret, last_time_step=time_step
        )
        await record_change(session, account, "auth.mfa_replaced")
    else:
        await mfa_repository.insert_credential(
            session,
            org_id=org_id,
            user_id=user_id,
            secret=pending.secret,
            last_time_step=time_step,
        )
        await record_enabled(session, org_id, user_id)
    recovery_codes = await renew_recovery_codes(session, account)
    return NewCodes(await end_change(session, account, mfa_verified=True), recovery_codes)


async def refuse_setup_code(
    session: AsyncSession, account: Account, pending: sessions_repository.PendingSetup
) -> AppError:
    """Count a wrong code or end the setup; returned, not raised, so that this is kept."""
    if pending.failures + 1 >= MAX_SETUP_FAILURES:
        await sessions_repository.drop_pending_setup(session, account.token_hash)
        return AppError(error_catalog.AUTH_MFA_ENROLLMENT_EXPIRED)
    await sessions_repository.count_setup_failure(session, account.token_hash)
    return AppError(error_catalog.AUTH_MFA_INVALID_CODE)


async def create_recovery_codes(
    session: AsyncSession, account: Account, check: PasswordCheck, code: str, cipher: SecretCipher
) -> NewCodes | AppError:
    """Replace all recovery codes by ten new ones."""
    await prove_password(session, account, check)
    proven = await prove_code(session, account, await lock_mfa(session, account), code, cipher)
    if isinstance(proven, AppError):
        return proven
    recovery_codes = await renew_recovery_codes(session, account)
    await record_change(session, account, "auth.recovery_codes_created", proven)
    return NewCodes(await end_change(session, account, mfa_verified=True), recovery_codes)


async def turn_off(
    session: AsyncSession, account: Account, check: PasswordCheck, code: str, cipher: SecretCipher
) -> str | AppError:
    """Remove the authenticator and its recovery codes; return the session's new token."""
    # Before anything is checked, so that the refusal costs neither an attempt nor a code.
    if account.mfa_required:
        raise AppError(error_catalog.AUTH_MFA_REQUIRED)
    await prove_password(session, account, check)
    proven = await prove_code(session, account, await lock_mfa(session, account), code, cipher)
    if isinstance(proven, AppError):
        return proven
    await mfa_repository.delete_recovery_codes(session, account.principal.user_id)
    await mfa_repository.delete_credential(session, account.principal.user_id)
    await record_change(session, account, "auth.mfa_disabled", proven)
    return await end_change(session, account, mfa_verified=False)


async def prove_password(session: AsyncSession, account: Account, check: PasswordCheck) -> str:
    """Check the user's password under the sign-in limits and return their username."""
    profile = await users_repository.get_profile(session, account.principal.user_id)
    # The same keys as at sign-in, so this page gives no extra guesses.
    keys = failure_keys(profile.username, check.client_ip)
    reserve_attempt(check.limiter, keys)
    candidate = await users_repository.find_login_candidate(session, profile.username)
    password_hash = None if candidate is None else candidate.password_hash
    if not await run_in_threadpool(verify_or_dummy, password_hash, check.password):
        raise AppError(error_catalog.AUTH_INVALID_CREDENTIALS)
    check.limiter.reset(keys)
    return profile.username


async def prove_code(
    session: AsyncSession,
    account: Account,
    credential: mfa_repository.Credential | None,
    code: str | None,
    cipher: SecretCipher,
) -> SecondFactor | AppError:
    """Check a code against the locked authenticator; a wrong one is counted and returned."""
    # The page was drawn for another state: MFA went on or off since.
    if credential is None or code is None:
        raise AppError(error_catalog.AUTH_MFA_STATE_CHANGED)
    return await check_second_factor(
        session,
        org_id=account.principal.org_id,
        user_id=account.principal.user_id,
        credential=credential,
        code=code,
        cipher=cipher,
    )


async def lock_mfa(session: AsyncSession, account: Account) -> mfa_repository.Credential | None:
    """Lock the user's authenticator for a change and end any sign-in that waits for a code."""
    user_id = account.principal.user_id
    credential = await mfa_repository.lock_credential(session, user_id)
    # The same order as verify_code and reset: credential first, then the challenge.
    await challenges_repository.delete_for_user(session, user_id)
    if credential is not None:
        return credential
    # Deleting waited for a sign-in setup that held its challenge; it may have added one.
    return await mfa_repository.lock_credential(session, user_id)


async def renew_recovery_codes(session: AsyncSession, account: Account) -> list[str]:
    """Delete the user's recovery codes and store ten new ones."""
    recovery_codes = new_recovery_codes()
    await mfa_repository.delete_recovery_codes(session, account.principal.user_id)
    await mfa_repository.insert_recovery_codes(
        session,
        org_id=account.principal.org_id,
        user_id=account.principal.user_id,
        code_hashes=[hash_recovery_code(recovery_code) for recovery_code in recovery_codes],
    )
    return recovery_codes


async def end_change(session: AsyncSession, account: Account, *, mfa_verified: bool) -> str:
    """Sign the user out everywhere else and return a new token for this session."""
    user_id = account.principal.user_id
    await sessions_repository.delete_other_sessions(
        session, user_id=user_id, keep_token_hash=account.token_hash
    )
    token = secrets.token_urlsafe(TOKEN_BYTES)
    rotated = await sessions_repository.rotate_session(
        session,
        user_id=user_id,
        token_hash=account.token_hash,
        new_token_hash=hash_token(token),
        mfa_verified=mfa_verified,
    )
    # Another change ended this session meanwhile; raising undoes this one.
    if not rotated:
        raise not_authenticated()
    return token


async def record_change(
    session: AsyncSession, account: Account, action: str, second_factor: SecondFactor | None = None
) -> None:
    """Audit a change to the user's own MFA and, when known, the factor that allowed it."""
    await audit.record(
        session,
        org_id=account.principal.org_id,
        actor_id=account.principal.user_id,
        action=action,
        entity_type="user",
        entity_id=account.principal.user_id,
        data={} if second_factor is None else {"second_factor": second_factor},
    )
