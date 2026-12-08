"""The outgoing message value and its MIME form with a deterministic Message-ID."""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from email.errors import MessageError
from email.headerregistry import Address
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.policy import default
from email.utils import formatdate

from openflow.core import error_catalog
from openflow.core.errors import AppError


@dataclass(frozen=True)
class OutgoingEmail:
    """A rendered message ready to send; never logged or stored (it holds the address and body)."""

    to: str
    subject: str
    html: str
    text: str
    idempotency_key: str

    def __repr__(self) -> str:
        """Hide the address and the body from accidental logging."""
        return "OutgoingEmail(<redacted>)"


def message_id_for(idempotency_key: str) -> str:
    """The Message-ID derived from the key: a retry reuses it, so receivers can deduplicate."""
    digest = hashlib.sha256(idempotency_key.encode()).hexdigest()[:32]
    return f"<{digest}@openflow>"


def validate_recipient(address: str) -> None:
    """Reject anything but one plain addr-spec; raises without ever including the address."""
    # Control characters (CR, LF, NUL...), whitespace and list/display-name syntax are refused.
    if any(not char.isprintable() or char.isspace() or char in ",;<>" for char in address):
        raise AppError(error_catalog.EMAIL_INVALID_RECIPIENT) from None
    try:
        parsed = Address(addr_spec=address)
    except ValueError, IndexError, UnicodeError, MessageError:
        # `from None`: the parser's message can contain the address.
        raise AppError(error_catalog.EMAIL_INVALID_RECIPIENT) from None
    # A usable address has a local part and a domain.
    if not parsed.username or not parsed.domain:
        raise AppError(error_catalog.EMAIL_INVALID_RECIPIENT) from None


def build_mime(
    email: OutgoingEmail, *, sender: str, extra_headers: Mapping[str, str] | None = None
) -> MIMEMultipart:
    """A multipart/alternative message (text first, html second) with the derived Message-ID."""
    validate_recipient(email.to)
    message = MIMEMultipart("alternative", policy=default)
    message["From"] = sender
    message["To"] = email.to
    # Header values may not contain line breaks (header injection): flatten them.
    message["Subject"] = " ".join(email.subject.splitlines())
    # RFC 5322 requires a Date; UTC in GMT form.
    message["Date"] = formatdate(localtime=False, usegmt=True)
    message["Message-ID"] = message_id_for(email.idempotency_key)
    # Optional headers such as Idempotency-Key for the mock provider.
    for name, value in (extra_headers or {}).items():
        message[name] = value
    # Parts in increasing preference: receivers show the last one they can render.
    message.attach(MIMEText(email.text, "plain", "utf-8", policy=default))
    message.attach(MIMEText(email.html, "html", "utf-8", policy=default))
    return message
