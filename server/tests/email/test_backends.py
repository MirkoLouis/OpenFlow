"""SMTP, mock_api and flaky email backends against a real Mailpit, plus settings."""

import random
import smtplib
import traceback
from datetime import timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.db import session_factory_for, set_org_context
from openflow.core.errors import AppError
from openflow.email.backends import (
    FlakyBackend,
    MockApiBackend,
    SmtpBackend,
    backend_from_settings,
)
from openflow.email.config import EmailSettings
from openflow.email.message import OutgoingEmail, build_mime, message_id_for
from tests.conftest import SeededUser
from tests.email.mailpit import MailpitServer, free_port


def make_settings(smtp_port: int, **overrides: str) -> EmailSettings:
    """Settings for a plain (no TLS) local SMTP server."""
    env = {
        "EMAIL_BACKEND": "smtp",
        "SMTP_HOST": "127.0.0.1",
        "SMTP_PORT": str(smtp_port),
        "SMTP_FROM": "noreply@openflow.test",
        "SMTP_TLS": "none",
        "EMAIL_TIMEOUT_SECONDS": "3",
    }
    env.update(overrides)
    return EmailSettings.from_env(env)


def make_email(key: str = "key-1") -> OutgoingEmail:
    """A sample message with a given idempotency key."""
    return OutgoingEmail(
        to="ada@example.test",
        subject="Hello",
        html="<p>Hi Ada</p>",
        text="Hi Ada",
        idempotency_key=key,
    )


async def delivery_rows(engine: AsyncEngine, org_id: UUID) -> int:
    """Number of mock delivery rows the org sees."""
    async with session_factory_for(engine)() as session, session.begin():
        await set_org_context(session, org_id)
        result = await session.execute(text("SELECT count(*) FROM email_mock_deliveries"))
        return result.scalar_one()


class ScriptedRandom(random.Random):
    """A random source with scripted draws: fault gate values, then a fixed fault choice."""

    def __init__(self, draws: list[float], fault: str) -> None:
        """Remember the gate draws and the fault to choose."""
        super().__init__(0)
        self.draws = draws
        self.fault = fault

    def random(self) -> float:
        """The next scripted draw."""
        return self.draws.pop(0)

    def choice(self, seq: Any) -> Any:
        """Always the scripted fault."""
        return next(item for item in seq if item == self.fault)


async def test_smtp_sends_multipart_with_deterministic_message_id(mailpit: MailpitServer) -> None:
    """A message arrives with text and html parts and the key-derived Message-ID."""
    backend = SmtpBackend(make_settings(mailpit.smtp_port))
    returned = await backend.send(make_email("abc"), org_id=UUID(int=1))
    assert returned == message_id_for("abc")
    assert returned.endswith("@openflow>")
    assert mailpit.count_by_message_id(returned) == 1
    stored = mailpit.message(mailpit.messages()[0]["ID"])
    assert stored["Subject"] == "Hello"
    assert "Hi Ada" in stored["Text"]
    assert "<p>Hi Ada</p>" in stored["HTML"]
    assert stored["From"]["Address"] == "noreply@openflow.test"
    assert stored["To"][0]["Address"] == "ada@example.test"


async def test_smtp_down_is_retryable() -> None:
    """A closed port maps to the retryable smtp_unavailable error."""
    backend = SmtpBackend(make_settings(free_port()))
    with pytest.raises(AppError) as raised:
        await backend.send(make_email(), org_id=UUID(int=1))
    assert raised.value.code == "dependency.smtp_unavailable"
    assert raised.value.retryable is True
    assert "ada@example.test" not in str(raised.value)


async def test_smtp_550_is_not_retryable(monkeypatch: pytest.MonkeyPatch) -> None:
    """A permanent 5xx recipient refusal maps to smtp_rejected, not retryable."""

    class FakeSmtp:
        """smtplib.SMTP stand-in that refuses every recipient."""

        def __init__(self, *args: object, **kwargs: object) -> None:
            """Accept and ignore the connection arguments."""

        def __enter__(self) -> FakeSmtp:
            """Context manager entry."""
            return self

        def __exit__(self, *exc: object) -> None:
            """Context manager exit."""

        def send_message(self, message: object, *args: object, **kwargs: object) -> None:
            """Refuse with a permanent error."""
            raise smtplib.SMTPRecipientsRefused({"ada@example.test": (550, b"no")})

    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    backend = SmtpBackend(make_settings(free_port()))
    with pytest.raises(AppError) as raised:
        await backend.send(make_email(), org_id=UUID(int=1))
    assert raised.value.code == "dependency.smtp_rejected"
    assert raised.value.retryable is False
    assert "ada@example.test" not in str(raised.value)
    assert raised.value.__cause__ is None


async def test_mock_api_second_send_same_key_does_not_resend(
    mailpit: MailpitServer, app_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """The same idempotency key delivers once and records one row."""
    backend = MockApiBackend(
        SmtpBackend(make_settings(mailpit.smtp_port)), session_factory_for(app_engine)
    )
    first = await backend.send(make_email("same"), org_id=org_a.org_id)
    second = await backend.send(make_email("same"), org_id=org_a.org_id)
    assert first == second == message_id_for("same")
    assert len(mailpit.messages()) == 1
    assert await delivery_rows(app_engine, org_a.org_id) == 1
    headers = mailpit.headers(mailpit.messages()[0]["ID"])
    assert headers["Idempotency-Key"] == ["same"]


async def test_mock_api_smtp_failure_rolls_back_record(
    app_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A failed SMTP send leaves no delivery row, so a retry can deliver."""
    backend = MockApiBackend(
        SmtpBackend(make_settings(free_port())), session_factory_for(app_engine)
    )
    with pytest.raises(AppError):
        await backend.send(make_email("down"), org_id=org_a.org_id)
    assert await delivery_rows(app_engine, org_a.org_id) == 0


async def test_flaky_dropped_ack_then_retry_delivers_once(
    mailpit: MailpitServer, app_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A dropped ack raises a timeout after delivery; the retry sends nothing more."""
    inner = MockApiBackend(
        SmtpBackend(make_settings(mailpit.smtp_port)), session_factory_for(app_engine)
    )
    # First call hits the fault gate (0.0 < rate), the second passes it (0.9 >= rate).
    backend = FlakyBackend(inner, rate=0.5, rng=ScriptedRandom([0.0, 0.9], "dropped_ack"))
    with pytest.raises(AppError) as raised:
        await backend.send(make_email("flaky"), org_id=org_a.org_id)
    assert raised.value.code == "dependency.email_api_timeout"
    assert len(mailpit.messages()) == 1
    await backend.send(make_email("flaky"), org_id=org_a.org_id)
    assert len(mailpit.messages()) == 1
    assert await delivery_rows(app_engine, org_a.org_id) == 1


@pytest.mark.parametrize(
    ("fault", "code"),
    [
        ("timeout", "dependency.email_api_timeout"),
        ("unavailable", "dependency.email_api_unavailable"),
    ],
)
async def test_flaky_faults_send_nothing(
    mailpit: MailpitServer,
    app_engine: AsyncEngine,
    org_a: SeededUser,
    fault: str,
    code: str,
) -> None:
    """Timeout and 503 faults raise their codes before anything is sent."""
    inner = MockApiBackend(
        SmtpBackend(make_settings(mailpit.smtp_port)), session_factory_for(app_engine)
    )
    backend = FlakyBackend(inner, rate=1.0, rng=ScriptedRandom([0.0], fault))
    with pytest.raises(AppError) as raised:
        await backend.send(make_email("fault"), org_id=org_a.org_id)
    assert raised.value.code == code
    assert mailpit.messages() == []


@pytest.mark.parametrize(
    "bad_address",
    [
        "a@b.test\r\nBcc: x@y.test",
        "no-at-sign-secret",
        "a@b.test, c@d.test",
        "a b@c.test",
        "@b.test",
    ],
)
@pytest.mark.parametrize("backend_name", ["smtp", "mock_api", "flaky"])
async def test_invalid_recipient_is_permanent_and_leaks_nothing(
    mailpit: MailpitServer,
    app_engine: AsyncEngine,
    org_a: SeededUser,
    backend_name: str,
    bad_address: str,
) -> None:
    """A malformed or header-injecting recipient fails permanently before any delivery or record."""
    settings = make_settings(mailpit.smtp_port, EMAIL_BACKEND=backend_name, EMAIL_FLAKY_RATE="0")
    backend = backend_from_settings(settings, session_factory_for(app_engine))
    email = OutgoingEmail(
        to=bad_address, subject="Hello", html="<p>x</p>", text="x", idempotency_key="bad"
    )
    with pytest.raises(AppError) as raised:
        await backend.send(email, org_id=org_a.org_id)
    error = raised.value
    assert error.code == "email.invalid_recipient"
    assert error.retryable is False
    assert mailpit.messages() == []
    assert await delivery_rows(app_engine, org_a.org_id) == 0
    rendered = "".join(traceback.format_exception(error)) + str(error) + repr(error.details)
    assert error.__cause__ is None
    assert error.__suppress_context__ is True
    for fragment in ("x@y.test", "Bcc", "secret", "c@d.test", "b@c.test"):
        assert fragment not in rendered


def test_backend_from_settings_selects_by_name(app_engine: AsyncEngine) -> None:
    """EMAIL_BACKEND picks the matching backend class."""
    factory = session_factory_for(app_engine)
    assert isinstance(backend_from_settings(make_settings(1), factory), SmtpBackend)
    mock = backend_from_settings(make_settings(1, EMAIL_BACKEND="mock_api"), factory)
    assert isinstance(mock, MockApiBackend)
    flaky = backend_from_settings(make_settings(1, EMAIL_BACKEND="flaky"), factory)
    assert isinstance(flaky, FlakyBackend)


def test_settings_missing_backend_is_config_error() -> None:
    """A missing EMAIL_BACKEND raises config.missing_setting naming the variable."""
    with pytest.raises(AppError) as raised:
        EmailSettings.from_env({"SMTP_HOST": "h", "SMTP_PORT": "25", "SMTP_FROM": "a@b.test"})
    assert raised.value.code == "config.missing_setting"
    assert "EMAIL_BACKEND" in raised.value.message


def test_settings_invalid_value_does_not_echo_it() -> None:
    """An invalid value is reported by name only."""
    with pytest.raises(AppError) as raised:
        make_settings(25, SMTP_PORT="not-a-port-secret")
    assert raised.value.code == "config.missing_setting"
    assert "SMTP_PORT" in raised.value.message
    assert "not-a-port-secret" not in raised.value.message


def test_settings_defaults() -> None:
    """Optional settings take their documented defaults."""
    settings = EmailSettings.from_env(
        {
            "EMAIL_BACKEND": "flaky",
            "SMTP_HOST": "h",
            "SMTP_PORT": "25",
            "SMTP_FROM": "a@b.test",
        }
    )
    assert settings.smtp_tls == "starttls"
    assert settings.email_flaky_rate == 0.3
    assert settings.email_flaky_seed is None
    assert settings.email_timeout_seconds == 10


def test_password_not_in_repr() -> None:
    """The SMTP password never shows in repr or str of the settings."""
    settings = make_settings(25, SMTP_USER="user", SMTP_PASSWORD="hunter2-secret")
    assert "hunter2-secret" not in repr(settings)
    assert "hunter2-secret" not in str(settings)
    assert settings.smtp_password is not None
    assert settings.smtp_password.get_secret_value() == "hunter2-secret"


def test_settings_refuse_plaintext_credentials_for_remote_host() -> None:
    """A login over SMTP_TLS=none to a non-loopback host is a config error naming variables only."""
    with pytest.raises(AppError) as raised:
        make_settings(25, SMTP_HOST="smtp.example.com", SMTP_USER="user", SMTP_PASSWORD="pw-secret")
    assert raised.value.code == "config.missing_setting"
    assert "SMTP_TLS" in raised.value.message
    assert "pw-secret" not in raised.value.message
    assert "smtp.example.com" not in raised.value.message


@pytest.mark.parametrize("host", ["127.0.0.1", "127.9.9.9", "localhost", "::1"])
def test_settings_allow_plaintext_credentials_on_loopback(host: str) -> None:
    """Loopback hosts may use credentials without TLS (dev Mailpit)."""
    settings = make_settings(25, SMTP_HOST=host, SMTP_USER="user", SMTP_PASSWORD="pw")
    assert settings.smtp_user == "user"


def test_settings_allow_remote_host_without_user_and_tls_none() -> None:
    """An unauthenticated relay without TLS sends no credentials, so it is allowed."""
    settings = make_settings(25, SMTP_HOST="relay.example.com")
    assert settings.smtp_user is None


async def test_smtp_not_supported_is_permanent(monkeypatch: pytest.MonkeyPatch) -> None:
    """SMTPNotSupportedError (no SMTPUTF8, no STARTTLS) cannot succeed on retry: smtp_rejected."""

    class FakeSmtp:
        """smtplib.SMTP stand-in whose server lacks a required extension."""

        def __init__(self, *args: object, **kwargs: object) -> None:
            """Accept and ignore the connection arguments."""

        def __enter__(self) -> FakeSmtp:
            """Context manager entry."""
            return self

        def __exit__(self, *exc: object) -> None:
            """Context manager exit."""

        def send_message(self, message: object, *args: object, **kwargs: object) -> None:
            """Fail as smtplib does when SMTPUTF8 is missing."""
            raise smtplib.SMTPNotSupportedError("SMTPUTF8 not supported by server")

    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    backend = SmtpBackend(make_settings(free_port()))
    with pytest.raises(AppError) as raised:
        await backend.send(make_email(), org_id=UUID(int=1))
    assert raised.value.code == "dependency.smtp_rejected"
    assert raised.value.retryable is False


def test_build_mime_sets_a_parseable_utc_date_header() -> None:
    """The message carries an RFC 5322 Date in GMT; the Message-ID stays deterministic."""
    message = build_mime(make_email(), sender="noreply@openflow.test")
    parsed = parsedate_to_datetime(message["Date"])
    assert parsed.utcoffset() == timedelta(0)
    assert message["Message-ID"] == message_id_for("key-1")
