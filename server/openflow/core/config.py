"""Application settings loaded from environment variables (fail fast when invalid)."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from openflow.core.mfa_secrets import SecretCipher

# Standard log levels accepted for LOG_LEVEL.
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
# Hostnames the demo tour accepts in ALLOWED_ORIGINS (urlsplit strips the IPv6 brackets).
LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})


def is_local_origin(origin: str) -> bool:
    """True only for an http(s) origin that parses cleanly and names a local host."""
    try:
        parts = urlsplit(origin)
        # Reading the port validates it; an invalid one raises ValueError.
        _ = parts.port
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and parts.hostname in LOCAL_HOSTNAMES


class Settings(BaseSettings):
    """Typed settings; missing required variables raise ValidationError at startup."""

    # hide_input_in_errors: validation errors must not echo raw input (DEMO_PASSWORD, DB URLs).
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    database_url: str = Field(min_length=1)
    migration_database_url: str = Field(min_length=1)
    session_ttl_hours: int = Field(default=12, gt=0)
    cookie_secure: bool = True
    log_level: LogLevel = "INFO"
    # Required (fail fast); NoDecode keeps the raw comma-separated string for the validator.
    allowed_origins: Annotated[list[str], NoDecode]
    web_dist_dir: str | None = None
    # Required: where generated PDFs are stored (downloads resolve paths below it).
    file_storage_dir: Path
    # Dev and tests show the raising function of internal errors in responses; production hides it.
    expose_internal_origin: bool = False
    # Guided demo tour: off by default; GET /api/demo hands out the sample password when on.
    demo_tour: bool = False
    demo_password: SecretStr | None = None
    demo_inbox_url: str = "http://localhost:8025"
    # A second factor is mandatory unless a local-only deployment turns it off.
    mfa_required: bool = True
    # Required: comma-separated keys encrypting authenticator secrets (first encrypts, all decrypt).
    mfa_encryption_keys: SecretStr

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> object:
        """Accept any casing of a level name by upper-casing strings."""
        # Non-strings are left for the type validation to reject.
        if not isinstance(value, str):
            return value
        return value.upper()

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def split_allowed_origins(cls, value: object) -> object:
        """Turn a comma-separated string into a list of trimmed, non-empty origins."""
        # Already a list (e.g. passed programmatically): keep as is.
        if not isinstance(value, str):
            return value
        return [origin.strip() for origin in value.split(",") if origin.strip()]

    @field_validator("mfa_encryption_keys")
    @classmethod
    def check_mfa_encryption_keys(cls, value: SecretStr) -> SecretStr:
        """Refuse an empty or malformed key list (the cipher's error never names a key)."""
        SecretCipher(value.get_secret_value())
        return value

    def require_local_origins(self, switch: str) -> None:
        """Raise unless ALLOWED_ORIGINS is non-empty and every entry is local."""
        # An empty list would pass the "every origin is local" check trivially.
        if not self.allowed_origins:
            raise ValueError(f"{switch} requires at least one ALLOWED_ORIGINS entry")
        remote = [origin for origin in self.allowed_origins if not is_local_origin(origin)]
        if remote:
            raise ValueError(
                f"{switch} requires every ALLOWED_ORIGINS entry to be localhost, 127.0.0.1 "
                f"or ::1; not local: {remote}"
            )

    @model_validator(mode="after")
    def check_local_only_switches(self) -> Self:
        """Limit the tour and an optional MFA to local origins; the tour needs a password."""
        # Turning the requirement off is only safe where no real user can reach the app.
        if not self.mfa_required:
            self.require_local_origins("MFA_REQUIRED=false")
        # The tour is off: DEMO_PASSWORD alone (used by seeding) is harmless.
        if not self.demo_tour:
            return self
        self.require_local_origins("DEMO_TOUR")
        # An empty password counts as missing.
        if self.demo_password is None or not self.demo_password.get_secret_value():
            raise ValueError("DEMO_TOUR requires DEMO_PASSWORD to be set")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance (built once, from the environment)."""
    return Settings()  # pyright: ignore[reportCallIssue]
