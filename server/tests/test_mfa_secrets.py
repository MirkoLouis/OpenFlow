"""Authenticator secrets: encryption, TOTP matching, recovery codes and the QR code."""

import re
from datetime import UTC, datetime
from uuid import uuid4

import pyotp
import pytest

from openflow.core.errors import AppError
from openflow.core.mfa_secrets import (
    SecretCipher,
    hash_recovery_code,
    matched_time_step,
    new_encryption_key,
    new_recovery_codes,
    new_totp_secret,
    normalize_code,
    qr_data_uri,
)

NOW = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)


def test_secret_round_trip() -> None:
    """A secret decrypts to itself for its user and never appears in the token."""
    cipher = SecretCipher(new_encryption_key())
    user_id = uuid4()
    token = cipher.encrypt(user_id, "ABC")
    assert cipher.decrypt(user_id, token) == "ABC"
    assert b"ABC" not in token


def test_secret_of_another_user_is_refused() -> None:
    """A value copied to another user's row does not decrypt."""
    cipher = SecretCipher(new_encryption_key())
    token = cipher.encrypt(uuid4(), "ABC")
    with pytest.raises(AppError) as raised:
        cipher.decrypt(uuid4(), token)
    assert raised.value.code == "auth.mfa_secret_unreadable"


def test_unknown_key_is_refused() -> None:
    """A cipher with another key fails with the same code and leaks neither token nor key."""
    user_id = uuid4()
    other_key = new_encryption_key()
    token = SecretCipher(new_encryption_key()).encrypt(user_id, "ABC")
    with pytest.raises(AppError) as raised:
        SecretCipher(other_key).decrypt(user_id, token)
    assert raised.value.code == "auth.mfa_secret_unreadable"
    assert token.decode() not in str(raised.value)
    assert other_key not in str(raised.value)


def test_old_key_still_decrypts_after_rotation() -> None:
    """The first key encrypts, later keys only decrypt, so a rotated value stays readable."""
    old, new = new_encryption_key(), new_encryption_key()
    user_id = uuid4()
    token = SecretCipher(old).encrypt(user_id, "ABC")
    assert SecretCipher(f"{new},{old}").decrypt(user_id, token) == "ABC"


@pytest.mark.parametrize("keys", ["", "not-a-key", f"{'x' * 3},{'y' * 3}"])
def test_invalid_keys_raise_value_error(keys: str) -> None:
    """Empty or malformed keys are refused when the cipher is built."""
    with pytest.raises(ValueError):
        SecretCipher(keys)


def test_matched_time_step_accepts_neighbours_only() -> None:
    """Codes of the previous, current and next step match; two steps away do not."""
    secret = new_totp_secret()
    totp = pyotp.TOTP(secret)
    current = totp.timecode(NOW)
    for offset in (-1, 0, 1):
        code = totp.at(NOW.timestamp() + offset * 30)
        assert matched_time_step(secret, code, at=NOW) == current + offset
    for offset in (-2, 2):
        assert matched_time_step(secret, totp.at(NOW.timestamp() + offset * 30), at=NOW) is None
    assert matched_time_step(secret, "", at=NOW) is None
    assert matched_time_step(secret, "abcdef", at=NOW) is None


def test_matched_time_step_ignores_typing_noise() -> None:
    """Spaces and full-width digits as an app shows them still match."""
    secret = new_totp_secret()
    code = pyotp.TOTP(secret).at(NOW)
    spaced = f"{code[:3]} {code[3:]}"
    assert matched_time_step(secret, spaced, at=NOW) is not None
    fullwidth = "".join(chr(ord(digit) + 0xFEE0) for digit in code)
    assert matched_time_step(secret, fullwidth, at=NOW) is not None


def test_recovery_codes() -> None:
    """Ten distinct codes of four dash-separated base32 groups."""
    codes = new_recovery_codes()
    assert len(set(codes)) == 10
    assert all(re.fullmatch(r"[A-Z2-7]{4}(-[A-Z2-7]{4}){3}", code) for code in codes)


def test_code_normalization() -> None:
    """Case, spaces, dashes and full-width digits are ignored."""
    assert normalize_code(" abcd-efgh ") == "ABCDEFGH"
    assert normalize_code("１２３ ４５６") == "123456"


@pytest.mark.parametrize("dash", ["\u2010", "\u2011", "\u2013", "\u2014", "\u2212", "\uff0d"])
def test_typographic_dashes_are_ignored(dash: str) -> None:
    """A code pasted from a document whose dashes were prettified still matches."""
    assert normalize_code(f"ABCD{dash}EFGH") == "ABCDEFGH"


def test_recovery_code_hash_ignores_formatting() -> None:
    """The hash of a code is the same however it is typed."""
    code = new_recovery_codes()[0]
    assert hash_recovery_code(code.lower().replace("-", " ")) == hash_recovery_code(code)
    assert len(hash_recovery_code(code)) == 32


def test_qr_is_an_svg_data_uri_without_the_secret_text() -> None:
    """The QR code is an inline SVG; the secret is encoded in modules, not written out."""
    secret = new_totp_secret()
    uri = qr_data_uri(secret, "a@example.test")
    assert uri.startswith("data:image/svg+xml")
    assert secret not in uri
