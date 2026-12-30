"""Login challenges: the step between a correct password and a session."""

import secrets
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import error_catalog
from openflow.core.db import set_org_context
from openflow.core.errors import AppError
from openflow.core.mfa_secrets import SecretCipher, new_totp_secret, qr_data_uri
from openflow.core.security import hash_token
from openflow.repositories import login_challenges as challenges_repository

# 32 random bytes, URL-safe encoded (43 characters).
TOKEN_BYTES = 32
# Entering a code is quick; installing an authenticator app or thinking up a password is not.
CODE_LIFETIME_MINUTES = 5
SETUP_LIFETIME_MINUTES = 15
PASSWORD_LIFETIME_MINUTES = 15
CHOICE_LIFETIME_MINUTES = 15


@dataclass(frozen=True)
class ChallengeIssued:
    """A challenge's raw token (for the cookie) and, for a setup, what the page must show."""

    token: str
    purpose: str
    max_age_seconds: int
    secret: str | None = None
    qr_data_uri: str | None = None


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


async def issue_code_challenge(
    session: AsyncSession, *, org_id: UUID, user_id: UUID
) -> ChallengeIssued:
    """Ask a user who has an authenticator for a code (the tenant context must be set)."""
    return await issue(
        session, org_id=org_id, user_id=user_id, purpose="code", lifetime=CODE_LIFETIME_MINUTES
    )


async def issue_password_challenge(
    session: AsyncSession, *, org_id: UUID, user_id: UUID
) -> ChallengeIssued:
    """Ask a user whose password is temporary for their own (the tenant context must be set)."""
    return await issue(
        session,
        org_id=org_id,
        user_id=user_id,
        purpose="password",
        lifetime=PASSWORD_LIFETIME_MINUTES,
    )


async def issue_choice_challenge(
    session: AsyncSession, *, org_id: UUID, user_id: UUID
) -> ChallengeIssued:
    """Ask the first owner whether they need MFA (the tenant context must be set)."""
    return await issue(
        session,
        org_id=org_id,
        user_id=user_id,
        purpose="mfa_choice",
        lifetime=CHOICE_LIFETIME_MINUTES,
    )


async def issue_setup_challenge(
    session: AsyncSession, *, org_id: UUID, user_id: UUID, username: str, cipher: SecretCipher
) -> ChallengeIssued:
    """Start an authenticator setup; the new secret is stored encrypted until it is confirmed."""
    secret = new_totp_secret()
    return await issue(
        session,
        org_id=org_id,
        user_id=user_id,
        purpose="setup",
        lifetime=SETUP_LIFETIME_MINUTES,
        pending_secret=cipher.encrypt(user_id, secret),
        secret=secret,
        qr=qr_data_uri(secret, username),
    )


async def issue(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    purpose: str,
    lifetime: int,
    pending_secret: bytes | None = None,
    secret: str | None = None,
    qr: str | None = None,
) -> ChallengeIssued:
    """Store the user's one challenge under a new token; only the token's hash is kept."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    await challenges_repository.replace_for_user(
        session,
        org_id=org_id,
        user_id=user_id,
        token_hash=hash_token(token),
        purpose=purpose,
        pending_secret=pending_secret,
        lifetime_minutes=lifetime,
    )
    return ChallengeIssued(token, purpose, lifetime * 60, secret=secret, qr_data_uri=qr)
