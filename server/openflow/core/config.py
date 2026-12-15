"""Application settings loaded from environment variables (fail fast when invalid)."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Standard log levels accepted for LOG_LEVEL.
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Typed settings; missing required variables raise ValidationError at startup."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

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


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance (built once, from the environment)."""
    return Settings()  # pyright: ignore[reportCallIssue]
