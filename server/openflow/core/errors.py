"""Application errors and handlers that render the standard error envelope."""

from typing import Any, cast

import structlog
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from openflow.core.logging import REQUEST_ID_HEADER, REQUEST_ID_STATE_KEY

logger = structlog.get_logger(__name__)

# Error codes for plain HTTP status codes raised by Starlette/FastAPI themselves.
STATUS_CODE_NAMES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    429: "too_many_requests",
}


class AppError(Exception):
    """Base class for expected errors, carrying a stable code and HTTP status."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int,
        details: dict[str, Any] | None = None,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Store the machine readable code, human message, HTTP status, details, headers."""
        super().__init__(message)
        self.headers = headers
        self.code = code
        self.message = message
        self.status = status
        self.details = details


class NotFound(AppError):
    """The requested resource does not exist (or is invisible to the caller)."""

    def __init__(self, message: str = "Not found", details: dict[str, Any] | None = None) -> None:
        """Create the error with its fixed code and status."""
        super().__init__("not_found", message, 404, details)


class Forbidden(AppError):
    """The caller is authenticated but lacks permission."""

    def __init__(
        self,
        message: str = "Forbidden",
        details: dict[str, Any] | None = None,
        *,
        code: str = "forbidden",
    ) -> None:
        """Create the error; code may be narrowed (e.g. missing_permission, bad_origin)."""
        super().__init__(code, message, 403, details)


class Unauthorized(AppError):
    """The caller is not authenticated."""

    def __init__(
        self,
        message: str = "Unauthorized",
        details: dict[str, Any] | None = None,
        *,
        code: str = "unauthorized",
    ) -> None:
        """Create the error; code may be narrowed (e.g. not_authenticated, invalid_credentials)."""
        super().__init__(code, message, 401, details)


class Conflict(AppError):
    """The request conflicts with the current state of the resource."""

    def __init__(
        self,
        message: str = "Conflict",
        details: dict[str, Any] | None = None,
        *,
        code: str = "conflict",
    ) -> None:
        """Create the error; code may be narrowed (e.g. last_owner, slug_taken)."""
        super().__init__(code, message, 409, details)


class TooManyRequests(AppError):
    """The caller exceeded a rate limit."""

    def __init__(
        self,
        message: str = "Too many requests",
        details: dict[str, Any] | None = None,
        *,
        code: str = "too_many_requests",
        retry_after_seconds: int | None = None,
    ) -> None:
        """Create the error; code may be narrowed; optionally advertise Retry-After."""
        headers = None if retry_after_seconds is None else {"Retry-After": str(retry_after_seconds)}
        super().__init__(code, message, 429, details, headers=headers)


class ValidationFailed(AppError):
    """The request is well formed but violates a business or input rule."""

    def __init__(
        self, message: str = "Validation failed", details: dict[str, Any] | None = None
    ) -> None:
        """Create the error with its fixed code and status."""
        super().__init__("validation_error", message, 422, details)


def error_response(
    status: int, code: str, message: str, details: dict[str, Any] | None = None
) -> JSONResponse:
    """Build a JSON response in the shared {"error": {code, message, details}} shape."""
    body = {"error": {"code": code, "message": message, "details": details}}
    return JSONResponse(status_code=status, content=body)


async def handle_app_error(_request: Request, exc: Exception) -> JSONResponse:
    """Render an AppError using its own code, message, status and details."""
    app_error = cast(AppError, exc)
    response = error_response(
        app_error.status, app_error.code, app_error.message, app_error.details
    )
    # Extra headers such as Retry-After.
    if app_error.headers:
        response.headers.update(app_error.headers)
    return response


async def handle_http_exception(_request: Request, exc: Exception) -> JSONResponse:
    """Map Starlette HTTP exceptions (404 unknown route, 405, ...) to error codes."""
    http_exc = cast(StarletteHTTPException, exc)
    code = STATUS_CODE_NAMES.get(http_exc.status_code, "http_error")
    response = error_response(http_exc.status_code, code, str(http_exc.detail))
    # Preserve headers such as Allow on 405.
    if http_exc.headers:
        response.headers.update(http_exc.headers)
    return response


async def handle_validation_error(_request: Request, exc: Exception) -> JSONResponse:
    """Map request validation failures to 422 validation_error with field details."""
    validation_exc = cast(RequestValidationError, exc)
    details = {"errors": jsonable_encoder(validation_exc.errors(), custom_encoder={Exception: str})}
    return error_response(422, "validation_error", "Request validation failed", details)


async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """Log unhandled exceptions and return a generic 500 without internals."""
    logger.error("unhandled_exception", exc_info=exc)
    response = error_response(500, "internal_error", "Internal server error")
    # This handler runs outside RequestIdMiddleware, so attach the id from the scope state.
    request_id = request.scope.get("state", {}).get(REQUEST_ID_STATE_KEY)
    # A request that failed before the middleware ran has no id to echo.
    if request_id:
        response.headers[REQUEST_ID_HEADER] = request_id
    return response


def install_error_handlers(app: FastAPI) -> None:
    """Register all exception handlers on the application."""
    app.add_exception_handler(AppError, handle_app_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_exception)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(Exception, handle_unexpected_error)
