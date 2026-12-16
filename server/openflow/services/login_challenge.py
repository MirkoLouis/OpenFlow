"""Issuing login challenges: the step between a correct password and a session."""

import secrets
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core.mfa_secrets import SecretCipher, new_totp_secret, qr_data_uri
from openflow.core.security import hash_token
from openflow.repositories import login_challenges as challenges_repository

# 32 random bytes, URL-safe encoded (43 characters).
TOKEN_BYTES = 32
# Entering a code is quick; installing an authenticator app takes longer.
CODE_LIFETIME_MINUTES = 5
SETUP_LIFETIME_MINUTES = 15


@dataclass(frozen=True)
class ChallengeIssued:
    """A challenge's raw token (for the cookie) and, for a setup, what the page must show."""

    token: str
    purpose: str
    max_age_seconds: int
    secret: str | None = None
    qr_data_uri: str | None = None


async def issue_code_challenge(
    session: AsyncSession, *, org_id: UUID, user_id: UUID
) -> ChallengeIssued:
    """Ask a user who has an authenticator for a code (the tenant context must be set)."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    await challenges_repository.replace_for_user(
        session,
        org_id=org_id,
        user_id=user_id,
        token_hash=hash_token(token),
        purpose="code",
        pending_secret=None,
        lifetime_minutes=CODE_LIFETIME_MINUTES,
    )
    return ChallengeIssued(token, "code", CODE_LIFETIME_MINUTES * 60)


async def issue_setup_challenge(
    session: AsyncSession, *, org_id: UUID, user_id: UUID, username: str, cipher: SecretCipher
) -> ChallengeIssued:
    """Start an authenticator setup; the new secret is stored encrypted until it is confirmed."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    secret = new_totp_secret()
    await challenges_repository.replace_for_user(
        session,
        org_id=org_id,
        user_id=user_id,
        token_hash=hash_token(token),
        purpose="setup",
        pending_secret=cipher.encrypt(user_id, secret),
        lifetime_minutes=SETUP_LIFETIME_MINUTES,
    )
    return ChallengeIssued(
        token,
        "setup",
        SETUP_LIFETIME_MINUTES * 60,
        secret=secret,
        qr_data_uri=qr_data_uri(secret, username),
    )
