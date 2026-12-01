"""Session token primitives shared by authentication code."""

import hashlib

# Name of the HttpOnly session cookie.
SESSION_COOKIE = "openflow_session"


def hash_token(token: str) -> bytes:
    """SHA-256 of the raw session token; only this hash is ever stored in the database."""
    return hashlib.sha256(token.encode("utf-8")).digest()
