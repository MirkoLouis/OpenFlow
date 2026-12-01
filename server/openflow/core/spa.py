"""Serve the built single page app: static files plus an index.html history fallback."""

from collections.abc import MutableMapping
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import BaseRoute, Match
from starlette.types import Message

from openflow.core.authz import public_route

# Hashed build output never changes under the same name, so it can be cached for a year.
ASSET_CACHE_CONTROL = "public, max-age=31536000, immutable"
# The entry document must always be revalidated so new deploys are picked up.
INDEX_CACHE_CONTROL = "no-cache"
ALL_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]


def resolve_inside(dist_root: Path, relative_path: str) -> Path | None:
    """Return the file for relative_path when it exists inside dist_root, else None."""
    # NUL bytes are never valid in paths and can truncate them in lower layers.
    if "\x00" in relative_path:
        return None
    candidate = (dist_root / relative_path).resolve()
    # Containment check after resolving symlinks and "..": must stay inside dist.
    if not candidate.is_relative_to(dist_root):
        return None
    return candidate if candidate.is_file() else None


async def allow_header_from_route(
    route: BaseRoute, request: Request, child_scope: MutableMapping[str, Any]
) -> str | None:
    """Let a partially matching route render its own 405 and return its Allow header."""
    started: list[Message] = []

    async def capture(message: Message) -> None:
        """Collect the response messages instead of sending them."""
        started.append(message)

    await route.handle({**request.scope, **child_scope}, request.receive, capture)
    # The first message carries the status line and headers.
    for message in started:
        if message["type"] != "http.response.start":
            continue
        raw_headers: list[tuple[bytes, bytes]] = message.get("headers", [])
        return next((value.decode() for key, value in raw_headers if key == b"allow"), None)
    return None


def mount_spa(app: FastAPI, dist_dir: Path) -> None:
    """Register a catch-all GET route; call it after every API router so those win."""
    dist_root = dist_dir.resolve()
    index_file = dist_root / "index.html"

    async def allowed_methods_header(request: Request) -> str | None:
        """Ask the routes that match the path but not the method what they allow (Allow)."""
        for route in request.app.router.routes:
            # The fallback routes registered here must not count as "known" routes.
            if getattr(route, "endpoint", None) in (reject_unknown_api, serve_spa):
                continue
            match, child_scope = route.matches(request.scope)
            if match is Match.PARTIAL:
                return await allow_header_from_route(route, request, child_scope)
        return None

    async def reject_unknown_api(request: Request) -> None:
        """404 (or 405 for a known path with the wrong method) in the JSON error shape."""
        allow = await allowed_methods_header(request)
        # A route that matches the path but not the method means 405, as without the SPA.
        if allow is not None:
            raise StarletteHTTPException(405, "Method Not Allowed", {"Allow": allow})
        raise StarletteHTTPException(status_code=404, detail="Not found")

    async def serve_spa(relative_path: str) -> FileResponse:
        """Serve a built file, or index.html for client side routes."""
        static_file = resolve_inside(dist_root, relative_path)
        # Not a real file: hand the route to the client side router.
        if static_file is None or static_file == index_file:
            return FileResponse(index_file, headers={"Cache-Control": INDEX_CACHE_CONTROL})
        return FileResponse(static_file, headers={"Cache-Control": cache_control_for(static_file)})

    def cache_control_for(static_file: Path) -> str:
        """Long cache for files under assets/, revalidate everything else."""
        if static_file.is_relative_to(dist_root / "assets"):
            return ASSET_CACHE_CONTROL
        return INDEX_CACHE_CONTROL

    # Registered before the SPA route: /api and /api/... never fall back to index.html.
    for api_path in ("/api", "/api/{rest:path}"):
        app.add_api_route(
            api_path,
            reject_unknown_api,
            methods=ALL_METHODS,
            include_in_schema=False,
            dependencies=[Depends(public_route())],
        )
    app.add_api_route(
        "/{relative_path:path}",
        serve_spa,
        methods=["GET", "HEAD"],
        include_in_schema=False,
        dependencies=[Depends(public_route())],
    )
