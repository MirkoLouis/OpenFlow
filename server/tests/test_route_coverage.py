"""Route coverage: every route declares a permission or is explicitly public."""

from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts

from openflow.core.config import Settings
from openflow.core.db import get_session
from openflow.core.permissions import REGISTRY
from openflow.main import create_app

# __openflow_permission__ is a registry key or the "authenticated" pseudo-check (login only).
MARKER_ATTRIBUTES = ("__openflow_permission__", "__openflow_public__")


def walk_dependants(dependant: Dependant) -> Iterator[Dependant]:
    """Yield the dependant and every nested sub-dependant, depth first."""
    yield dependant
    # Recurse into each declared dependency.
    for sub_dependant in dependant.dependencies:
        yield from walk_dependants(sub_dependant)


def effective_routes(app: FastAPI) -> list[RouteContext]:
    """Every route of the app with included routers expanded (mounts and plain routes too)."""
    return list(iter_route_contexts(app.routes))


def route_dependant(route: RouteContext) -> Dependant | None:
    """The route's effective dependant (including router level dependencies), if any."""
    return getattr(route, "dependant", None)


def route_marker_kinds(route: RouteContext) -> set[str]:
    """The distinct marker attributes found on the route's own dependency chain."""
    dependant = route_dependant(route)
    # A route without a dependant (Mount, plain Route) can carry no marker.
    if dependant is None:
        return set()
    return {
        attribute
        for sub_dependant in walk_dependants(dependant)
        for attribute in MARKER_ATTRIBUTES
        if getattr(sub_dependant.call, attribute, None)
    }


def route_has_marker(route: RouteContext) -> bool:
    """True when any dependency of the route carries a permission or public marker."""
    return bool(route_marker_kinds(route))


def route_label(route: RouteContext) -> str:
    """A readable identifier for failure messages."""
    return f"{type(route.original_route).__name__} {route.path}"


@pytest.fixture(params=["api_only", "with_spa"])
def app_variant(request: pytest.FixtureRequest, test_settings: Settings, tmp_path: Path) -> FastAPI:
    """The app built without and with the SPA mounted."""
    settings = test_settings
    # The SPA variant needs a real dist directory with an index.html.
    if request.param == "with_spa":
        (tmp_path / "index.html").write_text("<html></html>")
        settings = test_settings.model_copy(update={"web_dist_dir": str(tmp_path)})
    return create_app(settings)


def test_routes_are_actually_discovered(app_variant: FastAPI) -> None:
    """Guard against a blind walk: the real API routes must show up."""
    paths = {route.path for route in effective_routes(app_variant)}
    assert {
        "/api/health",
        "/api/auth/login",
        "/api/auth/me",
        "/api/auth/new-password",
        "/api/users",
        "/api/users/form-options",
        "/api/users/{user_id}",
        "/api/jobs",
        "/api/jobs/{job_id}",
        "/api/jobs/{job_id}/team",
        "/api/jobs-queue",
        "/api/jobs-queue/{job_id}",
        "/api/jobs-queue/{job_id}/retry",
        "/api/candidates",
        "/api/candidates/{candidate_id}",
        "/api/applications",
        "/api/applications/{application_id}/documents",
        "/api/documents/{document_id}/download",
        "/api/notifications",
        "/api/notifications/read-all",
        "/api/notifications/{notification_id}/read",
        "/api/pipeline-versions/{version_id}",
    } <= paths


def test_every_route_is_a_marked_api_route(app_variant: FastAPI) -> None:
    """No Mount, plain Route or docs route may exist: each must be an APIRoute with a marker."""
    unguarded = [
        route_label(route)
        for route in effective_routes(app_variant)
        if not isinstance(route.original_route, APIRoute) or not route_has_marker(route)
    ]
    assert unguarded == []


def test_every_route_has_exactly_one_marker_kind(app_variant: FastAPI) -> None:
    """A route is either public or permission-guarded, never both."""
    ambiguous = [
        route_label(route)
        for route in effective_routes(app_variant)
        if len(route_marker_kinds(route)) != 1
    ]
    assert ambiguous == []


def test_permission_markers_are_registry_keys_or_authenticated(app_variant: FastAPI) -> None:
    """A permission marker must be a real registry key or the "authenticated" pseudo-check."""
    markers = [
        getattr(sub_dependant.call, "__openflow_permission__", None)
        for route in effective_routes(app_variant)
        for sub_dependant in walk_dependants(route_dependant(route))  # pyright: ignore[reportArgumentType]
    ]
    assert [m for m in markers if m and m != "authenticated" and m not in REGISTRY] == []


def test_session_dependency_always_has_function_scope(app_variant: FastAPI) -> None:
    """A bare Depends(get_session) would commit after the response; only DbSession is allowed."""
    offenders = [
        route_label(route)
        for route in effective_routes(app_variant)
        for sub_dependant in walk_dependants(route_dependant(route))  # pyright: ignore[reportArgumentType]
        if sub_dependant.call is get_session and sub_dependant.scope != "function"
    ]
    assert offenders == []


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
async def test_builtin_docs_are_disabled(client: httpx.AsyncClient, path: str) -> None:
    """Interactive docs and the schema are not exposed."""
    assert (await client.get(path)).status_code == 404


async def test_protected_route_without_session_401(client: httpx.AsyncClient) -> None:
    """A protected route without a session cookie answers 401 not_authenticated."""
    response = await client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.not_authenticated"
