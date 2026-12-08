"""Email settings, read from the environment only (never part of the API settings)."""

import os
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from openflow.core import error_catalog
from openflow.core.errors import AppError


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
