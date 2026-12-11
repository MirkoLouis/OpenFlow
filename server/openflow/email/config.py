"""Email settings, read from the environment only (never part of the API settings)."""

import ipaddress
import os
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, model_validator

from openflow.core import error_catalog
from openflow.core.errors import AppError

# Variables named when the plaintext-credentials rule fails.
PLAINTEXT_CREDENTIAL_SETTINGS = ["SMTP_HOST", "SMTP_TLS", "SMTP_USER"]


def is_loopback_host(host: str) -> bool:
    """True for localhost and loopback IP literals (127.0.0.0/8, ::1)."""
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        # Not an IP literal: any other name is remote.
        return False


class EmailSettings(BaseModel):
    """Backend selection and SMTP connection settings; the password is a SecretStr."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    email_backend: Literal["smtp", "mock_api", "flaky"]
    smtp_host: str = Field(min_length=1)
    smtp_port: int = Field(ge=1, le=65535)
    smtp_from: str = Field(min_length=1)
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    smtp_tls: Literal["none", "starttls", "tls"] = "starttls"
    email_flaky_rate: float = Field(default=0.3, ge=0, le=1)
    email_flaky_seed: int | None = None
    email_timeout_seconds: float = Field(default=10, gt=0)

    @model_validator(mode="after")
    def refuse_plaintext_credentials(self) -> EmailSettings:
        """A login must not cross the network unencrypted: SMTP_TLS=none needs a loopback host."""
        # No user means no credentials are sent; any TLS mode protects them.
        if not self.smtp_user or self.smtp_tls != "none":
            return self
        if is_loopback_host(self.smtp_host):
            return self
        # An AppError is not a ValueError, so pydantic lets it through unwrapped.
        names = PLAINTEXT_CREDENTIAL_SETTINGS
        message = f"Plaintext credentials refused for a remote host: {', '.join(names)}"
        raise AppError(error_catalog.CONFIG_MISSING_SETTING, message, {"settings": names})

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> EmailSettings:
        """Build settings from the environment; a bad or missing value is a config error."""
        source = os.environ if env is None else env
        values: dict[str, str] = {}
        # Pick this class's variables only; an empty value counts as unset.
        for name in cls.model_fields:
            raw = source.get(name.upper())
            if raw:
                values[name] = raw
        try:
            return cls.model_validate(values)
        except ValidationError as error:
            # Name the variables only: the input values (a password) must never be echoed.
            names = sorted({str(problem["loc"][0]).upper() for problem in error.errors()})
            message = f"Missing or invalid email settings: {', '.join(names)}"
            raise AppError(
                error_catalog.CONFIG_MISSING_SETTING, message, {"settings": names}
            ) from None
