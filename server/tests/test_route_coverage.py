"""Route coverage: every route declares a permission or is explicitly public."""

from collections.abc import Iterator

import httpx
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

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


def route_has_marker(route: APIRoute) -> bool:
    """True when any dependency of the route carries a permission or public marker."""
    return any(
        getattr(sub_dependant.call, attribute, None)
        for sub_dependant in walk_dependants(route.dependant)
        for attribute in MARKER_ATTRIBUTES
    )


def test_permission_markers_are_registry_keys_or_authenticated(test_settings: Settings) -> None:
    """A permission marker must be a real registry key or the "authenticated" pseudo-check."""
    markers = [
        getattr(sub_dependant.call, "__openflow_permission__", None)
        for route in api_routes(test_settings)
        for sub_dependant in walk_dependants(route.dependant)
    ]
    assert [m for m in markers if m and m != "authenticated" and m not in REGISTRY] == []


def api_routes(settings: Settings) -> list[APIRoute]:
    """All APIRoute objects of a freshly built app."""
    return [route for route in create_app(settings).routes if isinstance(route, APIRoute)]


def test_every_route_declares_permission_or_public(test_settings: Settings) -> None:
    """No route may exist without require(...) or public_route()."""
    missing = [route.path for route in api_routes(test_settings) if not route_has_marker(route)]
    assert missing == []


def test_session_dependency_always_has_function_scope(test_settings: Settings) -> None:
    """A bare Depends(get_session) would commit after the response; only DbSession is allowed."""
    offenders = [
        route.path
        for route in api_routes(test_settings)
        for sub_dependant in walk_dependants(route.dependant)
        if sub_dependant.call is get_session and sub_dependant.scope != "function"
    ]
    assert offenders == []


async def test_protected_route_without_session_401(client: httpx.AsyncClient) -> None:
    """A protected route without a session cookie answers 401 not_authenticated."""
    response = await client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"
