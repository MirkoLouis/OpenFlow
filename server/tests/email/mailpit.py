"""A real Mailpit process for email tests: ephemeral ports, readiness wait and an API client."""

import json
import shutil
import socket
import subprocess
import time
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest

READY_DEADLINE_SECONDS = 15.0
HTTP_TIMEOUT_SECONDS = 5.0


def free_port() -> int:
    """An unused TCP port on localhost (bound and released, so a small reuse race remains)."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@dataclass(frozen=True)
class MailpitServer:
    """Connection details and API helpers of a running Mailpit."""

    smtp_port: int
    http_port: int

    def api(self, path: str, *, method: str = "GET") -> Any:
        """Call the Mailpit REST API and decode the JSON answer."""
        url = f"http://127.0.0.1:{self.http_port}/api/v1/{path}"
        request = urllib.request.Request(url, method=method)  # noqa: S310 - fixed localhost URL
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:  # noqa: S310
            body = response.read()
        # Mutating calls (DELETE) answer with the plain text "ok".
        if method != "GET":
            return body.decode()
        return json.loads(body)

    def messages(self) -> list[dict[str, Any]]:
        """Summaries of every stored message."""
        return self.api("messages")["messages"]

    def message(self, mailpit_id: str) -> dict[str, Any]:
        """The full stored message (headers, text and html parts) by Mailpit's own id."""
        return self.api(f"message/{mailpit_id}")

    def headers(self, mailpit_id: str) -> dict[str, list[str]]:
        """Every header of the stored message (name to values)."""
        return self.api(f"message/{mailpit_id}/headers")

    def count_by_message_id(self, message_id: str) -> int:
        """How many stored messages carry this Message-ID header (angle brackets optional)."""
        wanted = message_id.strip("<>")
        count = 0
        # Compare the stored Message-ID of every message exactly (no search-syntax reliance).
        for summary in self.messages():
            if summary["MessageID"].strip("<>") == wanted:
                count += 1
        return count

    def clear(self) -> None:
        """Delete every stored message."""
        self.api("messages", method="DELETE")


def wait_until_ready(server: MailpitServer, process: subprocess.Popen[bytes]) -> None:
    """Poll the list endpoint until Mailpit answers; fail the test run at the deadline."""
    deadline = time.monotonic() + READY_DEADLINE_SECONDS
    while time.monotonic() < deadline:
        # A process that already exited will never become ready.
        if process.poll() is not None:
            pytest.fail(f"mailpit exited early with code {process.returncode}")
        try:
            server.messages()
        except OSError:
            time.sleep(0.1)
            continue
        return
    pytest.fail("mailpit did not become ready before the deadline")


def start_mailpit() -> Iterator[MailpitServer]:
    """Start Mailpit on ephemeral ports, yield its handle and always kill it afterwards."""
    binary = shutil.which("mailpit")
    # Never skip: a missing binary means the suite cannot prove email delivery.
    if binary is None:
        pytest.fail("mailpit is not on PATH (run the tests inside `nix develop`)")
    server = MailpitServer(smtp_port=free_port(), http_port=free_port())
    process = subprocess.Popen(  # noqa: S603 - fixed binary, arguments are ports we chose
        [
            binary,
            "--smtp",
            f"127.0.0.1:{server.smtp_port}",
            "--listen",
            f"127.0.0.1:{server.http_port}",
            "--disable-version-check",
            "--quiet",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_until_ready(server, process)
        yield server
    finally:
        process.kill()
        process.wait()
