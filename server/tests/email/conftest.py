"""Email test fixtures."""

from collections.abc import Iterator

import pytest

from tests.email.mailpit import MailpitServer, start_mailpit


@pytest.fixture(scope="session")
def mailpit_server() -> Iterator[MailpitServer]:
    """One Mailpit process for the whole session."""
    yield from start_mailpit()


@pytest.fixture
def mailpit(mailpit_server: MailpitServer) -> MailpitServer:
    """The shared Mailpit with an empty mailbox."""
    mailpit_server.clear()
    return mailpit_server
