"""Authenticator secrets: encryption at rest, TOTP matching, recovery codes and the QR code."""

import base64
import hashlib
import secrets
import unicodedata
from datetime import datetime
from uuid import UUID

import pyotp
import segno
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from pyotp.exceptions import OTPVerificationError
from pyotp.totp import TOTP

from openflow.core import error_catalog
from openflow.core.errors import AppError

# Shown by authenticator apps next to the account name.
TOTP_ISSUER = "OpenFlow"
# Tolerance in 30 second steps on each side of the current one.
TOTP_WINDOW = 1
RECOVERY_CODE_COUNT = 10
# 10 random bytes are 80 bits and encode to exactly 16 base32 characters.
RECOVERY_CODE_BYTES = 10
RECOVERY_GROUP_SIZE = 4


def new_encryption_key() -> str:
    """A fresh key for MFA_ENCRYPTION_KEYS (32 random bytes, URL-safe base64)."""
    return Fernet.generate_key().decode()


class SecretCipher:
    """Encrypts authenticator secrets, bound to their owner, with a rotatable key list."""

    def __init__(self, keys: str) -> None:
        """Build from comma-separated keys: the first encrypts, all of them decrypt."""
        names = [key.strip() for key in keys.split(",") if key.strip()]
        # Never put the offending key in the message: it is a secret.
        try:
            self._fernet = MultiFernet([Fernet(key) for key in names])
        except ValueError:
            raise ValueError("MFA_ENCRYPTION_KEYS must hold valid, comma-separated keys") from None

    def encrypt(self, user_id: UUID, secret: str) -> bytes:
        """Encrypt the secret together with the owner's id, so a copied value is refused."""
        return self._fernet.encrypt(f"{user_id}:{secret}".encode())

    def decrypt(self, user_id: UUID, token: bytes) -> str:
        """Return the secret, or raise when the key is unknown or the value is another user's."""
        try:
            owner, _, secret = self._fernet.decrypt(token).decode().partition(":")
        except InvalidToken, UnicodeDecodeError:
            raise AppError(error_catalog.AUTH_MFA_SECRET_UNREADABLE) from None
        # The id binds the value to its row.
        if owner != str(user_id):
            raise AppError(error_catalog.AUTH_MFA_SECRET_UNREADABLE)
        return secret


def new_totp_secret() -> str:
    """A fresh base32 TOTP secret."""
    return pyotp.random_base32()


def is_dash(char: str) -> bool:
    """Any Unicode dash, or the minus sign, which documents also put in place of a dash."""
    return unicodedata.category(char) == "Pd" or char == "\N{MINUS SIGN}"


def normalize_code(text: str) -> str:
    """NFKC, upper case, and no whitespace or dashes: codes as people type them."""
    folded = unicodedata.normalize("NFKC", text).upper()
    return "".join(char for char in folded if not char.isspace() and not is_dash(char))


def matched_time_step(secret: str, code: str, *, at: datetime | None = None) -> int | None:
    """The time step a six-digit code matches (one step either way), or None."""
    cleaned = normalize_code(code)
    # Only six ASCII digits can be a code; this also keeps stray input out of PyOTP.
    if len(cleaned) != 6 or not (cleaned.isascii() and cleaned.isdigit()):
        return None
    try:
        return TOTP(secret).verify_and_get_timecode(cleaned, for_time=at, valid_window=TOTP_WINDOW)
    except OTPVerificationError:
        return None


def qr_data_uri(secret: str, username: str) -> str:
    """The provisioning QR code for an authenticator app, as an inline SVG data URI."""
    uri = TOTP(secret).provisioning_uri(name=username, issuer_name=TOTP_ISSUER)
    return segno.make(uri).svg_data_uri(scale=4)


def new_recovery_codes() -> list[str]:
    """Ten distinct single-use codes shaped XXXX-XXXX-XXXX-XXXX (80 random bits each)."""
    codes: list[str] = []
    # A repeat is astronomically unlikely, but the check keeps the promise of ten distinct codes.
    while len(codes) < RECOVERY_CODE_COUNT:
        raw = base64.b32encode(secrets.token_bytes(RECOVERY_CODE_BYTES)).decode()
        groups = [raw[i : i + RECOVERY_GROUP_SIZE] for i in range(0, len(raw), RECOVERY_GROUP_SIZE)]
        code = "-".join(groups)
        if code not in codes:
            codes.append(code)
    return codes


def hash_recovery_code(code: str) -> bytes:
    """SHA-256 of the normalized code (the codes are random and long, so no slow hash is needed)."""
    return hashlib.sha256(normalize_code(code).encode()).digest()
