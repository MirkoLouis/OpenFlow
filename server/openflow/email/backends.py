"""Email delivery backends: real SMTP, an idempotent mock provider and a fault injector."""

import asyncio
import random
import smtplib
import ssl
from collections.abc import Mapping
from email.mime.multipart import MIMEMultipart
from typing import Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from openflow.core import error_catalog
from openflow.core.db import set_org_context
from openflow.core.errors import AppError
from openflow.email.config import EmailSettings
from openflow.email.message import OutgoingEmail, build_mime, message_id_for, validate_recipient
from openflow.repositories import message_templates as templates_repository

# First SMTP reply code of a permanent failure.
PERMANENT_FAILURE_CODE = 500
FAULT_TIMEOUT = "timeout"
FAULT_UNAVAILABLE = "unavailable"
FAULT_DROPPED_ACK = "dropped_ack"
FAULTS = (FAULT_TIMEOUT, FAULT_UNAVAILABLE, FAULT_DROPPED_ACK)


class EmailBackend(Protocol):
    """Sends one message and returns its Message-ID; raises AppError on failure."""

    async def send(self, email: OutgoingEmail, *, org_id: UUID) -> str:
        """Deliver the message (idempotent per backend rules) and return the Message-ID."""
        ...


def reply_code_error(code: int) -> AppError:
    """Map an SMTP reply code: 5xx is permanent (rejected), anything else is retryable."""
    if code >= PERMANENT_FAILURE_CODE:
        return AppError(error_catalog.DEPENDENCY_SMTP_REJECTED)
    return AppError(error_catalog.DEPENDENCY_SMTP_UNAVAILABLE)


def map_smtp_error(error: Exception) -> AppError:
    """Translate an smtplib or socket failure; no address or reply text leaves this function."""
    # Every recipient refused: permanent when any refusal is a 5xx.
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        codes = [code for code, _ in error.recipients.values()]
        return reply_code_error(max(codes, default=0))
    # A missing server extension (SMTPUTF8, STARTTLS) never succeeds on retry.
    if isinstance(error, smtplib.SMTPNotSupportedError):
        return AppError(error_catalog.DEPENDENCY_SMTP_REJECTED)
    # Replies carrying a code (data, sender, auth, helo, connect errors).
    if isinstance(error, smtplib.SMTPResponseException):
        return reply_code_error(error.smtp_code)
    # Disconnects, timeouts, refused connections, TLS failures and other protocol errors.
    return AppError(error_catalog.DEPENDENCY_SMTP_UNAVAILABLE)


class SmtpBackend:
    """Delivers through an SMTP server with smtplib in a worker thread."""

    def __init__(self, settings: EmailSettings) -> None:
        """Keep the connection settings."""
        self.settings = settings

    def deliver_blocking(self, message: MIMEMultipart, recipient: str) -> None:
        """Connect, optionally upgrade to TLS and log in, then send the built message (blocking)."""
        settings = self.settings
        timeout = settings.email_timeout_seconds
        # Implicit TLS uses a dedicated class; the others start in plain text.
        if settings.smtp_tls == "tls":
            client = smtplib.SMTP_SSL(
                settings.smtp_host,
                settings.smtp_port,
                timeout=timeout,
                context=ssl.create_default_context(),
            )
        else:
            client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=timeout)
        with client:
            # Upgrade the plain connection before credentials or content are sent.
            if settings.smtp_tls == "starttls":
                client.starttls(context=ssl.create_default_context())
            # Authenticate only when a user is configured.
            if settings.smtp_user:
                password = (
                    settings.smtp_password.get_secret_value() if settings.smtp_password else ""
                )
                client.login(settings.smtp_user, password)
            client.send_message(message, from_addr=settings.smtp_from, to_addrs=[recipient])

    async def deliver(
        self, email: OutgoingEmail, extra_headers: Mapping[str, str] | None = None
    ) -> str:
        """Send in a thread, mapping failures to the taxonomy, and return the Message-ID."""
        # Build (and validate the recipient) before the thread: an invalid address never connects.
        message = build_mime(email, sender=self.settings.smtp_from, extra_headers=extra_headers)
        try:
            await asyncio.to_thread(self.deliver_blocking, message, email.to)
        except (OSError, smtplib.SMTPException) as error:
            # `from None`: the original error text can contain the recipient address.
            raise map_smtp_error(error) from None
        return message_id_for(email.idempotency_key)

    async def send(self, email: OutgoingEmail, *, org_id: UUID) -> str:
        """Deliver the message through SMTP."""
        return await self.deliver(email)


class MockApiBackend:
    """A provider stand-in that deduplicates by idempotency key in the database."""

    def __init__(
        self, smtp: SmtpBackend, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        """Keep the SMTP delivery and the session factory for the dedupe record."""
        self.smtp = smtp
        self.session_factory = session_factory

    async def send(self, email: OutgoingEmail, *, org_id: UUID) -> str:
        """Record the key, then send; a failed send rolls the record back so a retry delivers."""
        # An invalid address must not leave a delivery record behind.
        validate_recipient(email.to)
        message_id = message_id_for(email.idempotency_key)
        async with self.session_factory() as session, session.begin():
            await set_org_context(session, org_id)
            first_time = await templates_repository.record_mock_delivery(
                session,
                org_id=org_id,
                idempotency_key=email.idempotency_key,
                message_id=message_id,
            )
            # Already delivered under this key: acknowledge without sending again.
            if not first_time:
                return message_id
            await self.smtp.deliver(email, {"Idempotency-Key": email.idempotency_key})
        return message_id


class FlakyBackend:
    """Wraps the mock provider and injects timeouts, 503s and dropped acknowledgements."""

    def __init__(self, inner: MockApiBackend, rate: float, rng: random.Random) -> None:
        """Keep the wrapped backend, the fault probability and the random source."""
        self.inner = inner
        self.rate = rate
        self.rng = rng

    async def send(self, email: OutgoingEmail, *, org_id: UUID) -> str:
        """Pass through, or with probability `rate` raise one uniformly chosen fault."""
        # Reject bad input before any fault is drawn.
        validate_recipient(email.to)
        if self.rng.random() >= self.rate:
            return await self.inner.send(email, org_id=org_id)
        fault = self.rng.choice(FAULTS)
        # The provider never saw the request.
        if fault == FAULT_TIMEOUT:
            raise AppError(error_catalog.DEPENDENCY_EMAIL_API_TIMEOUT)
        # The provider answered 503 without processing it.
        if fault == FAULT_UNAVAILABLE:
            raise AppError(error_catalog.DEPENDENCY_EMAIL_API_UNAVAILABLE)
        # Dropped ack: the message is delivered but the caller sees a timeout.
        await self.inner.send(email, org_id=org_id)
        raise AppError(error_catalog.DEPENDENCY_EMAIL_API_TIMEOUT)


def backend_from_settings(
    settings: EmailSettings, session_factory: async_sessionmaker[AsyncSession]
) -> EmailBackend:
    """The backend named by EMAIL_BACKEND."""
    smtp = SmtpBackend(settings)
    if settings.email_backend == "smtp":
        return smtp
    mock = MockApiBackend(smtp, session_factory)
    if settings.email_backend == "mock_api":
        return mock
    # flaky: a seed makes the fault sequence reproducible.
    return FlakyBackend(mock, settings.email_flaky_rate, random.Random(settings.email_flaky_seed))
