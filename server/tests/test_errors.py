"""Error taxonomy core: ErrorSpec, catalog, AppError origin, envelope and logging."""

import re
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
import structlog
from sqlalchemy.exc import OperationalError

from openflow.core import error_catalog, errors
from openflow.core.config import Settings
from openflow.core.error_catalog import CATALOG, ErrorSpec
from openflow.core.errors import AppError
from openflow.main import create_app
from tests.conftest import LoginAs, SeededUser

LogEvents = list[dict[str, Any]]


async def raise_gate_failed() -> None:
    """Test route: raise a registered spec directly."""
    raise AppError(error_catalog.MOVE_GATE_FAILED)


async def boom() -> None:
    """Test route: raise an unexpected exception."""
    raise RuntimeError("kaboom")


async def database_down() -> None:
    """Test route: simulate a lost database connection."""
    raise OperationalError("SELECT 1", {}, Exception("connection refused"))


def build_client(settings: Settings) -> tuple[httpx.AsyncClient, Callable[[], Any]]:
    """An ASGI client over an app with the three test routes (unhandled errors do not re-raise)."""
    app = create_app(settings)
    app.add_api_route("/__test/gate", raise_gate_failed)
    app.add_api_route("/__test/boom", boom)
    app.add_api_route("/__test/db", database_down)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    http_client = httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
        headers={"Origin": "http://testserver"},
    )
    return http_client, app.state.engine.dispose


@pytest.fixture(autouse=True)
def test_package_counts_as_app_code(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let origin capture treat the test module's frames as application frames."""
    monkeypatch.setattr(errors, "APP_PACKAGE_PREFIXES", ("openflow.", "tests."))


@pytest_asyncio.fixture
async def taxonomy_client(test_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """Client with the test routes and internal origins exposed (the test settings)."""
    http_client, dispose = build_client(test_settings)
    async with http_client:
        yield http_client
    await dispose()


@pytest_asyncio.fixture
async def client_production(test_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """Client whose app hides internal origins like production."""
    settings = test_settings.model_copy(update={"expose_internal_origin": False})
    http_client, dispose = build_client(settings)
    async with http_client:
        yield http_client
    await dispose()


@pytest.fixture
def capture_logs() -> Iterator[LogEvents]:
    """Record structlog events emitted during the test (request the client fixture first)."""
    with structlog.testing.capture_logs() as logs:
        yield logs


def test_spec_rejects_bad_code() -> None:
    """A code outside <area>.<name> lower snake case is refused at construction."""
    for bad in ("Bad", "nodot", "a.B", "a.b.c", ".b", "a."):
        with pytest.raises(ValueError):
            ErrorSpec(bad, "validation", 422, "m", "x")


def test_retryable_defaults_from_kind() -> None:
    """None resolves from the kind; an explicit value wins."""
    assert ErrorSpec("a.b", "dependency", 503, "m", "x").retryable is True
    assert ErrorSpec("a.r", "rate_limited", 429, "m", "x").retryable is True
    assert ErrorSpec("a.c", "conflict", 409, "m", "x").retryable is False
    assert ErrorSpec("a.d", "dependency", 502, "m", "x", retryable=False).retryable is False


def test_catalog_codes_unique_and_match_names() -> None:
    """Every constant is named after its code and the catalog holds all of them."""
    constants = {
        name: value for name, value in vars(error_catalog).items() if isinstance(value, ErrorSpec)
    }
    assert constants
    for name, spec in constants.items():
        assert name == re.sub(r"\W", "_", spec.code).upper()
        assert CATALOG[spec.code] is spec
    assert len(CATALOG) == len(constants)


def test_duplicate_code_raises_at_build() -> None:
    """Two constants sharing a code fail the catalog build."""
    first = ErrorSpec("dup.code", "conflict", 409, "m", "x")
    second = ErrorSpec("dup.code", "conflict", 409, "m", "x")
    with pytest.raises(ValueError):
        error_catalog.build_catalog([first, second])


def test_app_error_defaults_and_origin() -> None:
    """Message defaults to the spec's; origin names the raising function and spec module."""
    err = AppError(error_catalog.MOVE_GATE_FAILED)
    assert err.message == error_catalog.MOVE_GATE_FAILED.message
    assert err.status == 422 and err.kind == "validation" and err.retryable is False
    assert err.origin.module == "move"
    assert err.origin.function == "tests.test_errors.test_app_error_defaults_and_origin"


async def test_app_error_envelope(taxonomy_client: httpx.AsyncClient) -> None:
    """The envelope carries kind, retryable, origin and request id."""
    response = await taxonomy_client.get("/__test/gate")
    body = response.json()["error"]
    assert response.status_code == 422
    assert body["code"] == "move.gate_failed" and body["kind"] == "validation"
    assert body["retryable"] is False
    assert body["origin"] == {"module": "move", "function": "tests.test_errors.raise_gate_failed"}
    assert body["request_id"]


async def test_request_id_in_body_matches_header(taxonomy_client: httpx.AsyncClient) -> None:
    """App errors and unexpected 500s echo the same id in body and header."""
    for path in ("/__test/gate", "/__test/boom"):
        response = await taxonomy_client.get(path, headers={"X-Request-ID": "abc-123"})
        assert response.json()["error"]["request_id"] == "abc-123"
        assert response.headers["X-Request-ID"] == "abc-123"


async def test_unexpected_error_origin_and_code(taxonomy_client: httpx.AsyncClient) -> None:
    """A stray exception is internal.unexpected with the raising function as origin."""
    response = await taxonomy_client.get("/__test/boom")
    body = response.json()["error"]
    assert response.status_code == 500 and body["code"] == "internal.unexpected"
    assert body["kind"] == "internal" and body["origin"]["module"] == "internal"
    assert body["origin"]["function"].endswith("boom")


async def test_internal_origin_hidden_in_production(client_production: httpx.AsyncClient) -> None:
    """Without expose_internal_origin the function of an internal error is null."""
    response = await client_production.get("/__test/boom")
    body = response.json()["error"]
    assert body["origin"]["function"] is None and body["origin"]["module"] == "internal"


async def test_database_error_is_dependency(taxonomy_client: httpx.AsyncClient) -> None:
    """A SQLAlchemy connectivity error is a retryable 503 dependency error."""
    response = await taxonomy_client.get("/__test/db")
    body = response.json()["error"]
    assert response.status_code == 503
    assert body["code"] == "dependency.database_unavailable"
    assert body["kind"] == "dependency" and body["retryable"] is True


async def test_origin_from_dependency(client: httpx.AsyncClient) -> None:
    """An error raised inside an authz dependency names that function."""
    response = await client.get("/api/jobs")
    body = response.json()["error"]
    assert body["code"] == "auth.not_authenticated"
    assert body["origin"]["function"].startswith("openflow.core.authz.")


async def test_http_exception_codes(client: httpx.AsyncClient) -> None:
    """Starlette status errors map to http.<name> with the new fields."""
    response = await client.get("/api/does-not-exist")
    body = response.json()["error"]
    assert response.status_code == 404 and body["code"] == "http.not_found"
    assert body["kind"] == "not_found"


async def test_error_logged_with_taxonomy_fields(
    client: httpx.AsyncClient, capture_logs: LogEvents
) -> None:
    """Each error response logs one app_error event with the taxonomy fields."""
    await client.get("/api/jobs")
    event = next(e for e in capture_logs if e["event"] == "app_error")
    required = {"code", "kind", "retryable", "origin_module", "origin_function", "request_id"}
    assert (required | {"org_id"}) <= event.keys()
    assert event["org_id"] is None and event["log_level"] == "warning"


async def test_org_id_bound_in_error_log(login_as: LoginAs, capture_logs: LogEvents) -> None:
    """An authenticated 4xx log line carries the caller's org id."""
    recruiter = await login_as("recruiter")
    capture_logs.clear()
    response = await recruiter.get("/api/jobs/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404
    event = next(e for e in capture_logs if e["event"] == "app_error")
    assert event["org_id"] is not None


async def test_unexpected_error_logged_at_error_level(
    taxonomy_client: httpx.AsyncClient, capture_logs: LogEvents
) -> None:
    """5xx logs at error level with the origin function even when hidden in responses."""
    await taxonomy_client.get("/__test/boom")
    event = next(e for e in capture_logs if e["event"] == "app_error")
    assert event["log_level"] == "error" and event["origin_function"].endswith("boom")


async def test_rate_limited_kind_and_retry_after(
    client: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """The login limiter answers rate_limited, retryable, with Retry-After."""
    payload = {"email": org_a.email, "password": "wrong"}
    for _ in range(5):
        await client.post("/api/auth/login", json=payload)
    response = await client.post("/api/auth/login", json=payload)
    body = response.json()["error"]
    assert response.status_code == 429 and body["code"] == "auth.too_many_attempts"
    assert body["kind"] == "rate_limited" and body["retryable"] is True
    assert int(response.headers["Retry-After"]) > 0
