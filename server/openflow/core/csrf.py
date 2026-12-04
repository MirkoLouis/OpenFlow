"""Origin check: blocks cross-site state-changing requests that carry the session cookie."""

from collections.abc import Iterable

from starlette.datastructures import Headers
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Receive, Scope, Send

from openflow.core import error_catalog
from openflow.core.errors import AppError, respond
from openflow.core.security import SESSION_COOKIE

# Methods that never change state and therefore need no origin check.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class OriginCheckMiddleware:
    """Reject cookie-authenticated unsafe requests whose Origin is missing or not allowed."""

    def __init__(self, app: ASGIApp, allowed_origins: Iterable[str]) -> None:
        """Store the wrapped app and the exact origins (scheme://host[:port]) that may call."""
        self.app = app
        self.allowed_origins = frozenset(allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass through unless this is an unsafe HTTP request carrying the session cookie."""
        if scope["type"] != "http" or scope["method"] in SAFE_METHODS:
            await self.app(scope, receive, send)
            return
        # Without the cookie there is no ambient credential for a forged request to abuse.
        if SESSION_COOKIE not in HTTPConnection(scope).cookies:
            await self.app(scope, receive, send)
            return
        if Headers(scope=scope).get("origin") in self.allowed_origins:
            await self.app(scope, receive, send)
            return
        response = respond(scope, AppError(error_catalog.REQUEST_BAD_ORIGIN))
        await response(scope, receive, send)
