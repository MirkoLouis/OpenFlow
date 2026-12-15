"""Settings loading and fail-fast behaviour."""

from pathlib import Path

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


@pytest.fixture
def demo_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> pytest.MonkeyPatch:
    """Required variables set, demo variables cleared, so only the demo rule can raise."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://a@h/d")
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql+psycopg://b@h/d")
    monkeypatch.setenv("FILE_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:8080")
    monkeypatch.delenv("DEMO_TOUR", raising=False)
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    return monkeypatch


@pytest.mark.parametrize(
    "origins",
    [
        "https://hr.example",
        "http://localhost:8080,https://hr.example",
        "localhost:8080",  # no scheme: hostname is None, so not local
        "not a url",
        "http://localhost.evil.example",
        "http://[::2]:8080",
        "http://localhost:notaport",  # unparsable port
        "http://[::1",  # unparsable netloc
    ],
)
def test_demo_tour_rejects_non_local_origins(
    demo_environment: pytest.MonkeyPatch, origins: str
) -> None:
    """The tour exposes a password, so any non-local or unparsable origin stops start-up."""
    demo_environment.setenv("ALLOWED_ORIGINS", origins)
    demo_environment.setenv("DEMO_TOUR", "true")
    demo_environment.setenv("DEMO_PASSWORD", "s3cret-sample")
    with pytest.raises(ValidationError, match="DEMO_TOUR") as raised:
        Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    assert "s3cret-sample" not in str(raised.value)


def test_demo_tour_requires_at_least_one_origin(demo_environment: pytest.MonkeyPatch) -> None:
    """An empty ALLOWED_ORIGINS must not pass the "every origin is local" check."""
    demo_environment.setenv("ALLOWED_ORIGINS", "")
    demo_environment.setenv("DEMO_TOUR", "true")
    demo_environment.setenv("DEMO_PASSWORD", "s3cret-sample")
    with pytest.raises(ValidationError, match="ALLOWED_ORIGINS"):
        Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


def test_empty_origins_still_start_with_the_tour_off(demo_environment: pytest.MonkeyPatch) -> None:
    """The origin requirement applies only when the tour is on."""
    demo_environment.setenv("ALLOWED_ORIGINS", "")
    settings = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    assert settings.allowed_origins == []


@pytest.mark.parametrize("password", [None, ""])
def test_demo_tour_requires_the_password(
    demo_environment: pytest.MonkeyPatch, password: str | None
) -> None:
    """A missing or empty DEMO_PASSWORD stops start-up when the tour is on."""
    demo_environment.setenv("DEMO_TOUR", "true")
    # An empty password counts as missing.
    if password is not None:
        demo_environment.setenv("DEMO_PASSWORD", password)
    with pytest.raises(ValidationError, match="DEMO_PASSWORD"):
        Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


@pytest.mark.parametrize(
    "origin", ["http://localhost:8080", "http://127.0.0.1:8080", "http://[::1]:8080"]
)
def test_demo_tour_accepts_local_origins(demo_environment: pytest.MonkeyPatch, origin: str) -> None:
    """Local origins with a password let the tour start."""
    demo_environment.setenv("ALLOWED_ORIGINS", origin)
    demo_environment.setenv("DEMO_TOUR", "true")
    demo_environment.setenv("DEMO_PASSWORD", "s3cret-sample")
    settings = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    assert settings.demo_tour is True
    assert settings.demo_password is not None
    assert settings.demo_password.get_secret_value() == "s3cret-sample"
    assert "s3cret-sample" not in repr(settings)


def test_demo_password_alone_keeps_the_tour_off(demo_environment: pytest.MonkeyPatch) -> None:
    """Environments exporting only DEMO_PASSWORD (no DEMO_TOUR) still start, tour off."""
    demo_environment.setenv("ALLOWED_ORIGINS", "https://hr.example")
    demo_environment.setenv("DEMO_PASSWORD", "s3cret-sample")
    settings = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    assert settings.demo_tour is False
