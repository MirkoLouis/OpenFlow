"""The format of usernames chosen from now on.

Sign-in never checks it: users from before usernames existed carry their email address, which
may contain other characters.
"""

import re

from openflow.core import error_catalog
from openflow.core.errors import AppError

# ASCII only, so a look-alike letter cannot imitate another user's name.
USERNAME_PATTERN = re.compile(r"[A-Za-z0-9._@-]{3,64}")


def normalize_username(raw: str) -> str:
    """Drop surrounding spaces and return the name, or raise user.invalid_username."""
    name = raw.strip()
    if not USERNAME_PATTERN.fullmatch(name):
        raise AppError(error_catalog.USER_INVALID_USERNAME)
    return name
