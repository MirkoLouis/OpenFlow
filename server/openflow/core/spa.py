"""Serve the built single page app: static files plus an index.html history fallback."""

from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from openflow.core.authz import public_route

# Hashed build output never changes under the same name, so it can be cached for a year.
ASSET_CACHE_CONTROL = "public, max-age=31536000, immutable"
# The entry document must always be revalidated so new deploys are picked up.
INDEX_CACHE_CONTROL = "no-cache"
API_PREFIX = "api"


def is_api_path(relative_path: str) -> bool:
    """True for "api" and everything below "api/": those never fall back to index.html."""
    return relative_path == API_PREFIX or relative_path.startswith(f"{API_PREFIX}/")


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


def mount_spa(app: FastAPI, dist_dir: Path) -> None:
    """Register a catch-all GET route; call it after every API router so those win."""
    dist_root = dist_dir.resolve()
    index_file = dist_root / "index.html"

    async def serve_spa(relative_path: str) -> FileResponse:
        """Serve a built file, or index.html for client side routes; API paths 404."""
        # Unknown API paths keep the JSON error shape (rendered by the HTTP exception handler).
        if is_api_path(relative_path):
            raise StarletteHTTPException(status_code=404, detail="Not found")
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

    app.add_api_route(
        "/{relative_path:path}",
        serve_spa,
        methods=["GET", "HEAD"],
        include_in_schema=False,
        dependencies=[Depends(public_route())],
    )
