"""Transaction semantics of the session dependency, and 500 handling on a test-only app."""

from collections.abc import AsyncIterator
from io import StringIO

import httpx
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import text

from openflow.core import error_catalog
from openflow.core.config import Settings
from openflow.core.db import DbSession
from openflow.core.errors import AppError
from openflow.core.logging import configure_logging
from openflow.main import create_app
from tests.conftest import TEST_ORIGIN

SECRET_PARAMETER = "person@secret.example"


def build_test_app(settings: Settings) -> FastAPI:
    """Create the real app and register test-only routes on it (not in production code)."""
    app = create_app(settings)

    async def commit_failure(session: DbSession) -> dict[str, str]:
        """Violate a deferred constraint so the failure only happens at COMMIT."""
        await session.execute(
            text("CREATE TEMP TABLE t (x int UNIQUE DEFERRABLE INITIALLY DEFERRED)")
        )
        await session.execute(text("INSERT INTO t VALUES (1)"))
        await session.execute(text("INSERT INTO t VALUES (1)"))
        return {"status": "would-be-ok"}

    async def write_then_raise(session: DbSession) -> None:
        """Create a temp table, then fail with an AppError so the transaction rolls back."""
        await session.execute(text("CREATE TEMP TABLE rollback_probe (x int)"))
        raise AppError(error_catalog.HTTP_CONFLICT, "boom")

    async def probe_exists(session: DbSession) -> dict[str, bool]:
        """Report whether the rollback probe table survived on the pooled connection."""
        result = await session.execute(text("SELECT to_regclass('pg_temp.rollback_probe')"))
        return {"exists": result.scalar_one() is not None}

    async def crash() -> None:
        """Raise an unexpected exception."""
        raise RuntimeError("secret internals")

    async def failing_statement(session: DbSession) -> None:
        """Fail in the database while carrying a value that must not be logged."""
        await session.execute(
            text("SELECT 1 / 0 WHERE CAST(:value AS text) <> ''"), {"value": SECRET_PARAMETER}
        )

    app.add_api_route("/api/test/failing-statement", failing_statement, methods=["GET"])
    app.add_api_route("/api/test/commit-failure", commit_failure, methods=["GET"])
    app.add_api_route("/api/test/write-then-raise", write_then_raise, methods=["GET"])
    app.add_api_route("/api/test/probe", probe_exists, methods=["GET"])
    app.add_api_route("/api/test/crash", crash, methods=["GET"])
    return app


@pytest_asyncio.fixture
async def test_client(test_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """Client for the test app; server exceptions become responses, not raised errors."""
    app = build_test_app(test_settings)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url=TEST_ORIGIN) as http_client:
        yield http_client
    await app.state.engine.dispose()


async def test_commit_failure_is_reported_not_2xx(test_client: httpx.AsyncClient) -> None:
    """A failing COMMIT must yield an error-shape response before the 2xx is sent."""
    response = await test_client.get("/api/test/commit-failure")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal.unexpected"
    assert "traceback" not in response.text.lower()


async def test_rollback_on_app_error(test_client: httpx.AsyncClient) -> None:
    """An AppError raised by the route rolls the transaction back and renders its shape."""
    response = await test_client.get("/api/test/write-then-raise")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "http.conflict"
    # The pooled connection is reused, so a surviving temp table would be visible here.
    probe = await test_client.get("/api/test/probe")
    assert probe.json() == {"exists": False}


async def test_500_carries_request_id_and_hides_internals(test_client: httpx.AsyncClient) -> None:
    """Unhandled errors keep the request id header and never leak the exception text."""
    response = await test_client.get("/api/test/crash", headers={"X-Request-ID": "req-500"})
    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == "req-500"
    assert "secret internals" not in response.text


async def test_logged_database_errors_leave_the_parameters_out(
    test_client: httpx.AsyncClient,
) -> None:
    """The rendered traceback names the statement, never the values bound to it."""
    # The real renderer: capture_logs keeps the exception object, whose repr never has them.
    log = StringIO()
    configure_logging("INFO", stream=log)
    response = await test_client.get("/api/test/failing-statement")
    assert response.status_code == 500
    assert "division by zero" in log.getvalue() and "SELECT 1 / 0" in log.getvalue()
    assert SECRET_PARAMETER not in log.getvalue()
