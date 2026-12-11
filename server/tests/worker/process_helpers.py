"""Helpers for tests that run the real `openflow worker` subprocess against the test database."""

import asyncio
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from tests.conftest import require_test_database, required_env

SERVER_DIR = Path(__file__).resolve().parents[2]
# Subprocesses are given only what they need; never the outer environment's DATABASE_URL.
# LD_LIBRARY_PATH: the nix shell supplies libstdc++ that greenlet (SQLAlchemy asyncio) loads.
PASSTHROUGH_ENV = ("HOME", "PYTHONPATH", "LD_LIBRARY_PATH", "LANG", "LC_ALL")


# The worker CLI fails fast without email settings; these never send anything (port 1 is closed).
DUMMY_EMAIL_ENV = {
    "EMAIL_BACKEND": "smtp",
    "SMTP_HOST": "127.0.0.1",
    "SMTP_PORT": "1",
    "SMTP_TLS": "none",
    "SMTP_FROM": "worker-test@openflow.localhost",
}


# The worker also requires a storage directory; one per test process is enough (kill-tests
# never generate documents) and SOFFICE_PATH keeps the default binary name explicit.
DUMMY_DOCUMENT_ENV = {
    "FILE_STORAGE_DIR": tempfile.mkdtemp(prefix="openflow-test-files-"),
    "SOFFICE_PATH": "soffice",
}


def worker_environment(**extra: str) -> dict[str, str]:
    """A minimal env: PATH, the guarded test DATABASE_URL, dummy email/document configs, extras."""
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONUNBUFFERED": "1"}
    # Pass through only the harmless variables the interpreter may need.
    for name in PASSTHROUGH_ENV:
        if name in os.environ:
            env[name] = os.environ[name]
    env["DATABASE_URL"] = require_test_database(required_env("TEST_DATABASE_URL"))
    env.update(DUMMY_EMAIL_ENV)
    env.update(DUMMY_DOCUMENT_ENV)
    env.update(extra)
    return env


def start_worker(*args: str, **extra_env: str) -> subprocess.Popen[bytes]:
    """Launch `python -m openflow worker ...` from server/ with the minimal env."""
    return subprocess.Popen(
        [sys.executable, "-m", "openflow", "worker", *args],
        cwd=SERVER_DIR,
        env=worker_environment(**extra_env),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


@contextmanager
def running_worker(*args: str, **extra_env: str) -> Iterator[subprocess.Popen[bytes]]:
    """Run a worker subprocess and always kill it on exit so a failing test never leaks one."""
    process = start_worker(*args, **extra_env)
    try:
        yield process
    finally:
        # Still alive means the test failed or aborted: kill it hard.
        if process.poll() is None:
            process.kill()
        process.wait()


async def wait_until(
    condition: Callable[[], Awaitable[Any]], timeout: float, interval: float = 0.05
) -> bool:
    """Poll the async condition until it is truthy or the deadline passes; True when it held."""
    deadline = time.monotonic() + timeout
    # Bounded polling: never an unbounded wait.
    while time.monotonic() < deadline:
        if await condition():
            return True
        await asyncio.sleep(interval)
    return False
