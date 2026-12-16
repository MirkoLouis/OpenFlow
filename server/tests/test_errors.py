"""Error taxonomy core: ErrorSpec, catalog, AppError origin, envelope and logging."""

import re
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
import structlog
from psycopg import errors as pg_errors
from sqlalchemy.exc import DBAPIError, IntegrityError, InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import error_catalog, errors
from openflow.core.authz import Principal
from openflow.core.config import Settings
from openflow.core.error_catalog import CATALOG, ErrorSpec
from openflow.core.errors import AppError
from openflow.main import create_app
from openflow.services import moves
from tests.conftest import TEST_ORIGIN, LoginAs, SeededUser

LogEvents = list[dict[str, Any]]


async def raise_gate_failed() -> None:
    """Test route: raise a registered spec directly."""
    raise AppError(error_catalog.MOVE_GATE_FAILED)


async def raise_with_cause() -> None:
    """Test route: a server side AppError chained to its cause."""
    try:
        raise RuntimeError("root cause")
    except RuntimeError as cause:
        raise AppError(error_catalog.INTERNAL_UNEXPECTED) from cause


async def boom() -> None:
    """Test route: raise an unexpected exception."""
    raise RuntimeError("kaboom")


async def database_down() -> None:
    """Test route: simulate a lost database connection."""
    raise OperationalError("SELECT 1", {}, Exception("connection refused"))


async def override_without_permission() -> None:
    """Test route: a principal without grants tries to override a gate."""
    nobody = Principal(uuid4(), uuid4(), frozenset(), {})
    moves.authorize_gate_override(nobody, "reason")


def database_failure_route(error: Exception) -> Callable[[], Any]:
    """A test route that raises the given database exception."""

    async def fail() -> None:
        """Raise the wrapped database error."""
        raise error

    return fail


def wrapped(sqlstate_class: type[Exception], *, invalidated: bool = False) -> DBAPIError:
    """An OperationalError wrapping a psycopg error of the given SQLSTATE class."""
    error = OperationalError("SELECT 1", {}, sqlstate_class("boom"))
    error.connection_invalidated = invalidated
    return error


DATABASE_FAILURES: dict[str, Exception] = {
    "deadlock": wrapped(pg_errors.DeadlockDetected),
    "serialization": wrapped(pg_errors.SerializationFailure),
    "lock": wrapped(pg_errors.LockNotAvailable),
    "cancel": wrapped(pg_errors.QueryCanceled),
    "connection": wrapped(pg_errors.ConnectionException),
    "invalidated": wrapped(pg_errors.OperationalError, invalidated=True),
    "interface": InterfaceError("SELECT 1", {}, Exception("connection closed")),
    "admin_shutdown": wrapped(pg_errors.AdminShutdown),
    "crash_shutdown": wrapped(pg_errors.CrashShutdown),
    "cannot_connect_now": wrapped(pg_errors.CannotConnectNow),
    "too_many_connections": wrapped(pg_errors.TooManyConnections),
    "other_operational": wrapped(pg_errors.DiskFull),
    "integrity": IntegrityError("INSERT", {}, pg_errors.UniqueViolation("dup")),
}


def build_client(settings: Settings) -> tuple[httpx.AsyncClient, Callable[[], Any]]:
    """An ASGI client over an app with the three test routes (unhandled errors do not re-raise)."""
    app = create_app(settings)
    app.add_api_route("/__test/gate", raise_gate_failed)
    app.add_api_route("/__test/boom", boom)
    app.add_api_route("/__test/caused", raise_with_cause)
    app.add_api_route("/__test/override", override_without_permission)
    app.add_api_route("/__test/db", database_down)
    # One route per synthetic database failure.
    for name, failure in DATABASE_FAILURES.items():
        app.add_api_route(f"/__test/db/{name}", database_failure_route(failure))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    http_client = httpx.AsyncClient(
        transport=transport,
        base_url=TEST_ORIGIN,
        headers={"Origin": TEST_ORIGIN},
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
    payload = {"username": org_a.username, "password": "wrong"}
    for _ in range(5):
        await client.post("/api/auth/login", json=payload)
    response = await client.post("/api/auth/login", json=payload)
    body = response.json()["error"]
    assert response.status_code == 429 and body["code"] == "auth.too_many_attempts"
    assert body["kind"] == "rate_limited" and body["retryable"] is True
    assert int(response.headers["Retry-After"]) > 0


@pytest.mark.parametrize(
    ("name", "status", "code"),
    [
        ("deadlock", 503, "dependency.database_conflict"),
        ("serialization", 503, "dependency.database_conflict"),
        ("lock", 503, "dependency.database_timeout"),
        ("cancel", 503, "dependency.database_timeout"),
        ("connection", 503, "dependency.database_unavailable"),
        ("invalidated", 503, "dependency.database_unavailable"),
        ("admin_shutdown", 503, "dependency.database_unavailable"),
        ("crash_shutdown", 503, "dependency.database_unavailable"),
        ("cannot_connect_now", 503, "dependency.database_unavailable"),
        ("too_many_connections", 503, "dependency.database_unavailable"),
        ("interface", 503, "dependency.database_unavailable"),
        ("other_operational", 500, "internal.unexpected"),
        ("integrity", 500, "internal.unexpected"),
    ],
)
async def test_database_failure_mapping(
    taxonomy_client: httpx.AsyncClient, name: str, status: int, code: str
) -> None:
    """Only connectivity, deadlock and timeout failures are dependency errors."""
    response = await taxonomy_client.get(f"/__test/db/{name}")
    body = response.json()["error"]
    assert (response.status_code, body["code"]) == (status, code)
    assert body["retryable"] is (status == 503)


async def test_validation_error_origin_is_the_endpoint(
    login_as: LoginAs,
) -> None:
    """A 422 on a request body names the matched route's endpoint."""
    recruiter = await login_as("recruiter")
    response = await recruiter.post("/api/jobs", json={})
    body = response.json()["error"]
    assert body["code"] == "request.validation_error"
    assert body["origin"]["module"] == "request"
    assert body["origin"]["function"].startswith("openflow.api.routers.jobs.")


async def test_unknown_route_origin_function_is_null(client: httpx.AsyncClient) -> None:
    """With no matched route and no application frame, origin.function is null."""
    body = (await client.get("/api/nope")).json()["error"]
    assert body["origin"]["function"] is None


async def test_helper_built_error_reports_the_raising_function(
    taxonomy_client: httpx.AsyncClient,
) -> None:
    """A move without permission names the function that raised, not the helper."""
    body = (await taxonomy_client.get("/__test/override")).json()["error"]
    assert body["code"] == "authz.missing_permission"
    assert body["origin"]["function"] == "openflow.services.moves.authorize_gate_override"


def test_unraised_error_keeps_construction_origin() -> None:
    """An error that is never raised keeps the frame that built it."""
    err = AppError(error_catalog.REQUEST_BAD_ORIGIN)
    assert err.origin.function == (
        "tests.test_errors.test_unraised_error_keeps_construction_origin"
    )


def test_new_business_codes_registered() -> None:
    """Business rules have their own codes, separate from request validation."""
    for code in (
        "job.invalid_schedule",
        "org.invalid_name",
        "org.invalid_slug",
        "user.invalid_email",
        "org.password_too_short",
    ):
        assert CATALOG[code].kind == "validation" and CATALOG[code].http_status == 422


async def test_server_side_app_error_logs_its_cause(
    taxonomy_client: httpx.AsyncClient, capture_logs: LogEvents
) -> None:
    """A 5xx AppError raised from a cause logs that cause; a 4xx one carries none."""
    await taxonomy_client.get("/__test/caused")
    await taxonomy_client.get("/__test/gate")
    server_side = next(e for e in capture_logs if e["code"] == "internal.unexpected")
    assert isinstance(server_side["exc_info"], RuntimeError)
    assert server_side["origin_function"].endswith("raise_with_cause")
    client_side = next(e for e in capture_logs if e["code"] == "move.gate_failed")
    assert "exc_info" not in client_side


@pytest.mark.parametrize(
    ("failure", "status", "code"),
    [
        (wrapped(pg_errors.AdminShutdown), 503, "dependency.database_unavailable"),
        (wrapped(pg_errors.DiskFull), 500, "internal.unexpected"),
    ],
)
async def test_health_database_failure_uses_the_shared_mapping(
    client: httpx.AsyncClient,
    capture_logs: LogEvents,
    monkeypatch: pytest.MonkeyPatch,
    failure: DBAPIError,
    status: int,
    code: str,
) -> None:
    """Health maps via the shared handler: one app_error line carrying the cause, no extras."""

    async def failing_execute(*args: Any, **kwargs: Any) -> None:
        """Stand in for a database that failed mid-request."""
        raise failure

    monkeypatch.setattr(AsyncSession, "execute", failing_execute)
    response = await client.get("/api/health")
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)
    # Exactly one log event: the app_error line, with the cause and the health origin.
    assert [e["event"] for e in capture_logs] == ["app_error"]
    assert capture_logs[0]["exc_info"] is failure
    # The test module counts as application code, so the innermost frame is the stand-in.
    assert capture_logs[0]["origin_function"].endswith("failing_execute")


async def test_validation_error_never_echoes_the_submitted_value(
    client: httpx.AsyncClient, capture_logs: LogEvents
) -> None:
    """A 422 names the field and the kind of failure but not what was submitted, nor logs it."""
    secret = "S3cr3t-value-" + "x" * 2000
    response = await client.post(
        "/api/auth/login", json={"username": "a@x.test", "password": secret}
    )
    assert response.status_code == 422
    body = response.json()["error"]
    assert body["code"] == "request.validation_error"
    assert any(item["loc"][-1] == "password" for item in body["details"]["errors"])
    assert secret not in response.text
    assert "S3cr3t-value" not in response.text
    assert "S3cr3t-value" not in str(capture_logs)
