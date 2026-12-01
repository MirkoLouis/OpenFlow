"""Application errors and handlers that render the standard error envelope."""

from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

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
        self, code: str, message: str, status: int, details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details


class NotFound(AppError):
    """The requested resource does not exist (or is invisible to the caller)."""

    def __init__(self, message: str = "Not found", details: dict[str, Any] | None = None) -> None:
        super().__init__("not_found", message, 404, details)


class Forbidden(AppError):
    """The caller is authenticated but lacks permission."""

    def __init__(self, message: str = "Forbidden", details: dict[str, Any] | None = None) -> None:
        super().__init__("forbidden", message, 403, details)


class Unauthorized(AppError):
    """The caller is not authenticated."""

    def __init__(
        self, message: str = "Unauthorized", details: dict[str, Any] | None = None
    ) -> None:
        super().__init__("unauthorized", message, 401, details)


class Conflict(AppError):
    """The request conflicts with the current state of the resource."""

    def __init__(self, message: str = "Conflict", details: dict[str, Any] | None = None) -> None:
        super().__init__("conflict", message, 409, details)


class ValidationFailed(AppError):
    """The request is well formed but violates a business or input rule."""

    def __init__(
        self, message: str = "Validation failed", details: dict[str, Any] | None = None
    ) -> None:
        super().__init__("validation_error", message, 422, details)


def error_response(
    status: int, code: str, message: str, details: dict[str, Any] | None = None
) -> JSONResponse:
    """Build a JSON response in the shared {"error": {code, message, details}} shape."""
    body = {"error": {"code": code, "message": message, "details": details}}
    return JSONResponse(status_code=status, content=body)


async def handle_app_error(_request: Request, exc: Exception) -> JSONResponse:
    """Render an AppError using its own code, message, status and details."""
    assert isinstance(exc, AppError)
    return error_response(exc.status, exc.code, exc.message, exc.details)


async def handle_http_exception(_request: Request, exc: Exception) -> JSONResponse:
    """Map Starlette HTTP exceptions (404 unknown route, 405, ...) to error codes."""
    assert isinstance(exc, StarletteHTTPException)
    code = STATUS_CODE_NAMES.get(exc.status_code, "http_error")
    response = error_response(exc.status_code, code, str(exc.detail))
    # Preserve headers such as Allow on 405.
    if exc.headers:
        response.headers.update(exc.headers)
    return response


async def handle_validation_error(_request: Request, exc: Exception) -> JSONResponse:
    """Map request validation failures to 422 validation_error with field details."""
    assert isinstance(exc, RequestValidationError)
    details = {"errors": jsonable_encoder(exc.errors(), custom_encoder={Exception: str})}
    return error_response(422, "validation_error", "Request validation failed", details)


async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
    """Log unhandled exceptions and return a generic 500 without internals."""
    logger.error("unhandled_exception", exc_info=exc)
    return error_response(500, "internal_error", "Internal server error")


def install_error_handlers(app: FastAPI) -> None:
    """Register all exception handlers on the application."""
    app.add_exception_handler(AppError, handle_app_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_exception)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(Exception, handle_unexpected_error)
