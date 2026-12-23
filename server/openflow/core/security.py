"""Session token and password primitives shared by authentication code."""

import hashlib

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# Name of the HttpOnly session cookie.
SESSION_COOKIE = "openflow_session"

# Name of the HttpOnly cookie that carries a login challenge (sent to /api/auth only).
LOGIN_CHALLENGE_COOKIE = "openflow_login"

# The shortest password a person may choose.
PASSWORD_MIN_LENGTH = 8

# Argon2id with the library defaults.
_PASSWORD_HASHER = PasswordHasher()


def hash_token(token: str) -> bytes:
    """SHA-256 of the raw session token; only this hash is ever stored in the database."""
    return hashlib.sha256(token.encode("utf-8")).digest()


def hash_password(password: str) -> str:
    """Argon2id hash (with embedded salt and parameters) of the password."""
    return _PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Whether the password matches the hash; a malformed hash counts as a mismatch."""
    try:
        return _PASSWORD_HASHER.verify(password_hash, password)
    except VerifyMismatchError, VerificationError, InvalidHashError:
        return False
