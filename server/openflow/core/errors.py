"""Application errors, origin capture and handlers that render the taxonomy error envelope."""

import sys
from typing import Any, NamedTuple

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from openflow.core import error_catalog
from openflow.core.error_catalog import ErrorKind, ErrorSpec
from openflow.core.logging import ORG_ID_STATE_KEY, REQUEST_ID_HEADER, REQUEST_ID_STATE_KEY

logger = structlog.get_logger(__name__)

# Frames of modules starting with one of these are application code for origin capture.
APP_PACKAGE_PREFIXES: tuple[str, ...] = ("openflow.",)

# Starlette/FastAPI status codes mapped to their registered specs.
HTTP_STATUS_SPECS: dict[int, ErrorSpec] = {
    400: error_catalog.HTTP_BAD_REQUEST,
    401: error_catalog.HTTP_UNAUTHORIZED,
    403: error_catalog.HTTP_FORBIDDEN,
    404: error_catalog.HTTP_NOT_FOUND,
    405: error_catalog.HTTP_METHOD_NOT_ALLOWED,
    409: error_catalog.HTTP_CONFLICT,
    413: error_catalog.HTTP_PAYLOAD_TOO_LARGE,
    415: error_catalog.HTTP_UNSUPPORTED_MEDIA_TYPE,
    422: error_catalog.HTTP_VALIDATION_ERROR,
    429: error_catalog.HTTP_TOO_MANY_REQUESTS,
}


# SQLSTATEs: deadlock_detected and serialization_failure; lock_not_available and query_canceled.
DATABASE_CONFLICT_SQLSTATES = frozenset({"40P01", "40001"})
DATABASE_TIMEOUT_SQLSTATES = frozenset({"55P03", "57014"})
# admin_shutdown, crash_shutdown, cannot_connect_now and too_many_connections: the server is
# (briefly) not accepting this connection, like a connection exception.
DATABASE_UNAVAILABLE_SQLSTATES = frozenset({"57P01", "57P02", "57P03", "53300"})


class Origin(NamedTuple):
    """Where an error came from: the owning module and the raising function."""

    module: str
    function: str | None


def qualified_function_name(module_name: str, qualname: str) -> str:
    """The dotted name of a function: its module plus its qualified name."""
    return f"{module_name}.{qualname}"


def raise_site_function() -> str:
    """The function of the first stack frame outside this module (the raise site)."""
    frame = sys._getframe(1)  # pyright: ignore[reportPrivateUsage]
    # Skip frames of this module (constructors, helpers, handlers) to reach the caller.
    while frame is not None and frame.f_globals.get("__name__") == __name__:
        frame = frame.f_back
    if frame is None:
        return "unknown"
    return qualified_function_name(frame.f_globals.get("__name__", "?"), frame.f_code.co_qualname)


class AppError(Exception):
    """An expected error: a registered ErrorSpec plus message, details and origin."""

    def __init__(
        self,
        spec: ErrorSpec,
        message: str | None = None,
        details: dict[str, Any] | None = None,
        *,
        headers: dict[str, str] | None = None,
        cause_origin: Origin | None = None,
    ) -> None:
        """Copy the spec's fields and capture the origin (or take the one of the cause)."""
        resolved_message = spec.message if message is None else message
        super().__init__(resolved_message)
        self.spec = spec
        self.code = spec.code
        self.kind: ErrorKind = spec.kind
        # Resolved to a bool by ErrorSpec.__post_init__.
        self.retryable = bool(spec.retryable)
        self.status = spec.http_status
        self.message = resolved_message
        self.details = details
        self.headers = headers
        # An explicit origin is final; otherwise the handler refines it from the traceback.
        self.origin_is_final = cause_origin is not None
        function = cause_origin.function if cause_origin else raise_site_function()
        self.origin = Origin(spec.module, function)


def innermost_app_function(exc: BaseException) -> str | None:
    """The innermost traceback frame in application code, or None when there is none."""
    function = None
    traceback = exc.__traceback__
    # Walk outermost to innermost; the last application frame wins.
    while traceback is not None:
        frame = traceback.tb_frame
        module_name = frame.f_globals.get("__name__", "")
        if module_name.startswith(APP_PACKAGE_PREFIXES):
            function = qualified_function_name(module_name, frame.f_code.co_qualname)
        traceback = traceback.tb_next
    return function


def endpoint_function(scope: Scope) -> str | None:
    """The matched route's endpoint as a dotted name, or None when no route matched."""
    endpoint = scope.get("endpoint")
    if endpoint is None:
        return None
    return qualified_function_name(endpoint.__module__, endpoint.__qualname__)


def origin_of_exception(exc: BaseException, scope: Scope | None = None) -> Origin:
    """An internal origin: the innermost application frame, else the matched endpoint."""
    function = innermost_app_function(exc)
    # Framework raised errors (validation, 404/405) have no application frame.
    if function is None and scope is not None:
        function = endpoint_function(scope)
    return Origin(error_catalog.INTERNAL_UNEXPECTED.module, function)


def error_body(
    err: AppError, request_id: str | None, expose_internal_origin: bool
) -> dict[str, Any]:
    """The response envelope; internal errors hide origin.function unless exposed."""
    hide_function = err.kind == "internal" and not expose_internal_origin
    origin = {
        "module": err.origin.module,
        "function": None if hide_function else err.origin.function,
    }
    return {
        "error": {
            "code": err.code,
            "message": err.message,
            "details": err.details,
            "kind": err.kind,
            "retryable": err.retryable,
            "origin": origin,
            "request_id": request_id,
        }
    }


def log_app_error(err: AppError, **context: Any) -> None:
    """Emit one app_error event with the taxonomy fields (5xx at error, 4xx at warning)."""
    # Request and org ids default to the bound log context (None outside a request).
    bound = structlog.contextvars.get_contextvars()
    fields: dict[str, Any] = {
        "code": err.code,
        "kind": err.kind,
        "retryable": err.retryable,
        "status": err.status,
        "origin_module": err.origin.module,
        "origin_function": err.origin.function,
        "request_id": bound.get("request_id"),
        "org_id": bound.get("org_id"),
    }
    fields.update(context)
    emit = logger.error if err.status >= 500 else logger.warning
    emit("app_error", **fields)


def respond(scope: Scope, err: AppError, cause: BaseException | None = None) -> JSONResponse:
    """Log the error and build its JSON response, echoing the request id from the scope."""
    state = scope.get("state", {})
    request_id = state.get(REQUEST_ID_STATE_KEY)
    settings = getattr(scope["app"].state, "settings", None) if "app" in scope else None
    expose = bool(getattr(settings, "expose_internal_origin", False))
    log_context: dict[str, Any] = {"request_id": request_id, "org_id": state.get(ORG_ID_STATE_KEY)}
    # The traceback only matters for server side failures.
    if cause is not None:
        log_context["exc_info"] = cause
    log_app_error(err, **log_context)
    response = JSONResponse(status_code=err.status, content=error_body(err, request_id, expose))
    # Extra headers such as Retry-After or Allow.
    if err.headers:
        response.headers.update(err.headers)
    # The catch-all handler runs outside RequestIdMiddleware, so set the header here too.
    if request_id:
        response.headers[REQUEST_ID_HEADER] = request_id
    return response


def spec_for_status(status_code: int) -> ErrorSpec:
    """The registered spec for a plain HTTP status; unknown ones use a fallback by class."""
    known = HTTP_STATUS_SPECS.get(status_code)
    if known is not None:
        return known
    # Unknown server side statuses are internal, unknown client side ones are http.error.
    if status_code >= 500:
        return error_catalog.HTTP_SERVER_ERROR
    return error_catalog.HTTP_ERROR


def refine_origin(err: AppError) -> None:
    """Point the origin at the raise statement, not the helper that built the error."""
    raised_in = innermost_app_function(err)
    if raised_in is not None and not err.origin_is_final:
        err.origin = Origin(err.spec.module, raised_in)


def cause_for_log(err: AppError) -> BaseException | None:
    """The chained cause of a server side error (its traceback is worth logging), else None."""
    return err.__cause__ if err.status >= 500 else None


def as_app_error(error: Exception) -> AppError:
    """Normalize any failure to a taxonomy error (database trouble keeps its dependency code)."""
    if isinstance(error, AppError):
        return error
    origin = origin_of_exception(error)
    # Connectivity, deadlock and timeout failures map exactly like the API handlers (which are
    # registered for these two types only); other database errors stay internal.
    spec = (
        database_error_spec(error) if isinstance(error, OperationalError | InterfaceError) else None
    )
    if spec is not None:
        return AppError(spec, cause_origin=origin)
    # Name the exception type only: its text may carry connection strings or SQL.
    message = f"{error_catalog.INTERNAL_UNEXPECTED.message} ({type(error).__name__})"
    return AppError(error_catalog.INTERNAL_UNEXPECTED, message, cause_origin=origin)


async def handle_app_error(request: Request, exc: Exception) -> JSONResponse:
    """Render an AppError using its own spec, message, details and headers."""
    assert isinstance(exc, AppError)
    refine_origin(exc)
    return respond(request.scope, exc, cause=cause_for_log(exc))


async def handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
    """Map Starlette HTTP exceptions (404 unknown route, 405, ...) to http.* specs."""
    assert isinstance(exc, StarletteHTTPException)
    err = AppError(
        spec_for_status(exc.status_code),
        str(exc.detail),
        headers=dict(exc.headers) if exc.headers else None,
        cause_origin=origin_of_exception(exc, request.scope),
    )
    # Fallback specs carry a generic status; the response keeps the one that was raised.
    err.status = exc.status_code
    return respond(request.scope, err)


async def handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    """Map request validation failures to request.validation_error with field details."""
    assert isinstance(exc, RequestValidationError)
    # Only where (loc) and what kind (type) failed: input, ctx and msg can quote the submitted
    # value (a password, a code), which must not be echoed back or logged.
    details = {
        "errors": [{"loc": list(item["loc"]), "type": item["type"]} for item in exc.errors()]
    }
    err = AppError(
        error_catalog.REQUEST_VALIDATION_ERROR,
        details=details,
        cause_origin=origin_of_exception(exc, request.scope),
    )
    return respond(request.scope, err)


def database_error_spec(exc: DBAPIError) -> ErrorSpec | None:
    """The dependency spec for a database failure, or None when it is not a dependency problem."""
    sqlstate = getattr(exc.orig, "sqlstate", None)
    # No SQLSTATE means no connection was established; class 08 is a connection exception.
    if (
        exc.connection_invalidated
        or sqlstate is None
        or sqlstate.startswith("08")
        or sqlstate in DATABASE_UNAVAILABLE_SQLSTATES
    ):
        return error_catalog.DEPENDENCY_DATABASE_UNAVAILABLE
    if sqlstate in DATABASE_CONFLICT_SQLSTATES:
        return error_catalog.DEPENDENCY_DATABASE_CONFLICT
    if sqlstate in DATABASE_TIMEOUT_SQLSTATES:
        return error_catalog.DEPENDENCY_DATABASE_TIMEOUT
    return None


async def handle_database_error(request: Request, exc: Exception) -> JSONResponse:
    """Map connectivity, deadlock and timeout failures to retryable dependency errors."""
    assert isinstance(exc, DBAPIError)
    spec = database_error_spec(exc)
    # Any other database failure is a defect on our side.
    if spec is None:
        return await handle_unexpected_error(request, exc)
    err = AppError(spec, cause_origin=origin_of_exception(exc, request.scope))
    return respond(request.scope, err, cause=exc)


async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """Log unhandled exceptions with their origin and return a generic 500 without internals."""
    err = AppError(
        error_catalog.INTERNAL_UNEXPECTED, cause_origin=origin_of_exception(exc, request.scope)
    )
    return respond(request.scope, err, cause=exc)


def install_error_handlers(app: FastAPI) -> None:
    """Register all exception handlers on the application."""
    app.add_exception_handler(AppError, handle_app_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_exception)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(OperationalError, handle_database_error)
    app.add_exception_handler(InterfaceError, handle_database_error)
    app.add_exception_handler(Exception, handle_unexpected_error)
