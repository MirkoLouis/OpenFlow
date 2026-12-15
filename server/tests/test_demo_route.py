"""The demo tour route exists only when the tour setting is on."""

from collections.abc import AsyncIterator

import httpx
import pytest_asyncio
from fastapi import FastAPI
from pydantic import SecretStr

from openflow.core.config import Settings
from openflow.main import create_app
from tests.conftest import TEST_ORIGIN
from tests.test_route_coverage import effective_routes, route_marker_kinds


@pytest_asyncio.fixture
async def demo_app(test_settings: Settings) -> AsyncIterator[FastAPI]:
    """App built with the tour on (the origin guard only runs when loading from the env)."""
    settings = test_settings.model_copy(
        update={"demo_tour": True, "demo_password": SecretStr("openflow-demo")}
    )
    app = create_app(settings)
    yield app
    await app.state.engine.dispose()


async def test_demo_route_does_not_exist_by_default(client: httpx.AsyncClient) -> None:
    """With the default settings the route is absent."""
    assert (await client.get("/api/demo")).status_code == 404


async def test_demo_route_returns_password_and_inbox(demo_app: FastAPI) -> None:
    """With the tour on, anyone can read the sample password and the inbox URL."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=demo_app),
        base_url=TEST_ORIGIN,
        headers={"Origin": TEST_ORIGIN},
    ) as http_client:
        response = await http_client.get("/api/demo")
    assert response.status_code == 200
    assert response.json() == {"password": "openflow-demo", "inbox_url": "http://localhost:8025"}


def test_demo_route_declares_an_access_rule(demo_app: FastAPI) -> None:
    """The demo route carries exactly one marker (public), like every other route."""
    demo_routes = [route for route in effective_routes(demo_app) if route.path == "/api/demo"]
    assert len(demo_routes) == 1
    assert route_marker_kinds(demo_routes[0]) == {"__openflow_public__"}
