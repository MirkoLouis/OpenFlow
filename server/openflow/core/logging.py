"""Structured JSON logging and request id propagation."""

import logging
import re
import sys
import uuid
from collections.abc import MutableMapping
from typing import Any, TextIO
from uuid import UUID

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUEST_ID_HEADER = "X-Request-ID"
# Caller supplied ids are accepted only when they look like this (no spaces, no control chars).
REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
# Key under which the id is stored in the ASGI scope state for error handlers.
REQUEST_ID_STATE_KEY = "request_id"
# Key under which the authenticated org id is stored, so error handlers can log it.
ORG_ID_STATE_KEY = "org_id"


def configure_logging(level: str, stream: TextIO | None = None) -> None:
    """Configure structlog and stdlib logging: one JSON object per line, on stdout by default."""
    log_level = logging.getLevelNamesMapping().get(level.upper(), logging.INFO)
    target = stream or sys.stdout
    logging.basicConfig(format="%(message)s", stream=target, level=log_level, force=True)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        logger_factory=structlog.PrintLoggerFactory(file=target),
        cache_logger_on_first_use=False,
    )


def bind_org_id(scope: MutableMapping[str, Any], org_id: UUID) -> None:
    """Record the caller's org in the log context and the scope state (read by error handlers)."""
    structlog.contextvars.bind_contextvars(org_id=str(org_id))
    scope.setdefault("state", {})[ORG_ID_STATE_KEY] = str(org_id)


def resolve_request_id(candidate: str | None) -> str:
    """Return the caller's id when it matches the safe pattern, else a fresh UUID."""
    # Hostile or missing values are replaced, never echoed or logged.
    if candidate is None or not REQUEST_ID_PATTERN.fullmatch(candidate):
        return str(uuid.uuid4())
    return candidate


class RequestIdMiddleware:
    """Read or create X-Request-ID, bind it to the log context and echo it back."""

    def __init__(self, app: ASGIApp) -> None:
        """Store the wrapped ASGI application."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Wrap HTTP requests; other scope types pass through untouched."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = resolve_request_id(Headers(scope=scope).get(REQUEST_ID_HEADER))
        # Keep the id in scope state so the outermost 500 handler can still read it.
        scope.setdefault("state", {})[REQUEST_ID_STATE_KEY] = request_id
        structlog.contextvars.bind_contextvars(request_id=request_id)

        async def send_with_request_id(message: Message) -> None:
            """Add the request id header to the response start message."""
            # Only the response start message carries headers.
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            # Never leak the id into the next request handled on this task.
            structlog.contextvars.unbind_contextvars("request_id", "org_id")
