"""Keep answers about sign-in and users out of every cache, errors included."""

from collections.abc import Iterable

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Answers that can carry a secret, a code or a session decision.
SIGN_IN_PATHS = frozenset(
    {
        "/api/auth/login",
        "/api/auth/new-password",
        "/api/auth/mfa-choice",
        "/api/auth/mfa",
        "/api/auth/mfa/setup",
        "/api/auth/mfa/verify",
        "/api/auth/mfa/enrollment",
        "/api/auth/mfa/enrollment/confirm",
        "/api/auth/mfa/recovery-codes",
        "/api/auth/mfa/disable",
    }
)
# These and everything below them: personal data and temporary passwords.
NO_STORE_PREFIXES = ("/api/users",)


class NoStoreMiddleware:
    """Add Cache-Control: no-store to every answer for the given paths and prefixes.

    A middleware, not a route dependency: headers set on an injected Response are lost when
    a route raises or returns its own response, and this also covers answers produced before
    the route runs (origin check, validation).
    """

    def __init__(
        self,
        app: ASGIApp,
        paths: Iterable[str] = SIGN_IN_PATHS,
        prefixes: Iterable[str] = NO_STORE_PREFIXES,
    ) -> None:
        """Store the wrapped app, the exact paths and the path prefixes to protect."""
        self.app = app
        self.paths = frozenset(paths)
        self.prefixes = tuple(prefixes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Wrap send for matching HTTP requests; pass everything else through."""
        if scope["type"] != "http" or not self.covers_path(scope["path"]):
            await self.app(scope, receive, send)
            return

        async def send_with_header(message: Message) -> None:
            """Set the header on the response start, whoever produced it."""
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_with_header)

    def covers_path(self, path: str) -> bool:
        """Whether the path is listed, is a prefix or lies below one."""
        if path in self.paths:
            return True
        # The slash keeps look-alikes such as /api/users-export out.
        return any(path == prefix or path.startswith(f"{prefix}/") for prefix in self.prefixes)
