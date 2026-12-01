"""Application settings loaded from environment variables (fail fast when invalid)."""

from functools import lru_cache
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Origin of the Vite dev server, used when ALLOWED_ORIGINS is not set.
DEFAULT_ALLOWED_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


class Settings(BaseSettings):
    """Typed settings; missing required variables raise ValidationError at startup."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    migration_database_url: str
    session_ttl_hours: int = 12
    cookie_secure: bool = True
    log_level: str = "INFO"
    # NoDecode keeps the raw comma-separated string for the validator below.
    allowed_origins: Annotated[list[str], NoDecode] = DEFAULT_ALLOWED_ORIGINS
    web_dist_dir: str | None = None

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def split_allowed_origins(cls, value: object) -> object:
        """Turn a comma-separated string into a list of trimmed, non-empty origins."""
        if not isinstance(value, str):
            return value
        return [origin.strip() for origin in value.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance (built once, from the environment)."""
    return Settings()  # pyright: ignore[reportCallIssue]
