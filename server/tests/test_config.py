"""Settings loading and fail-fast behaviour."""

import pytest
from pydantic import ValidationError

from openflow.core.config import Settings


def test_settings_fail_fast_without_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing DATABASE_URL must raise at construction time."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


def test_settings_fail_fast_without_allowed_origins(monkeypatch: pytest.MonkeyPatch) -> None:
    """ALLOWED_ORIGINS has no default and must be provided."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://a@h/d")
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql+psycopg://b@h/d")
    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


@pytest.mark.parametrize(("name", "value"), [("LOG_LEVEL", "LOUD"), ("SESSION_TTL_HOURS", "0")])
def test_settings_reject_invalid_values(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    """Unknown log levels and non-positive session TTLs are rejected at startup."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://a@h/d")
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql+psycopg://b@h/d")
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://a.example")
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


def test_settings_defaults_and_origin_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Defaults apply and ALLOWED_ORIGINS is split on commas."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://a@h/d")
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql+psycopg://b@h/d")
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://a.example, http://b.example")
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    settings = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    assert settings.session_ttl_hours == 12
    assert settings.cookie_secure is True
    assert settings.log_level == "INFO"
    assert settings.allowed_origins == ["http://a.example", "http://b.example"]
    assert settings.web_dist_dir is None


def test_settings_fail_fast_without_migration_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing MIGRATION_DATABASE_URL must raise at construction time."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://a@h/d")
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://a.example")
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


@pytest.mark.parametrize("name", ["DATABASE_URL", "MIGRATION_DATABASE_URL"])
def test_settings_reject_empty_database_urls(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """An empty database URL is as invalid as a missing one."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://a@h/d")
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql+psycopg://b@h/d")
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://a.example")
    monkeypatch.setenv(name, "")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
