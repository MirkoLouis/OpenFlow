"""SPA serving: index fallback, traversal safety, API 404 shape and cache headers."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from openflow.core.config import Settings
from openflow.main import create_app
from tests.conftest import TEST_ORIGIN

# Encoded, backslash and NUL variants of path traversal.
TRAVERSAL_PATHS = (
    "/../secret.txt",
    "/assets/%2e%2e/%2e%2e/secret.txt",
    "/%2e%2e/secret.txt",
    "/%2e%2e%2fsecret.txt",
    "/..%2fsecret.txt",
    "/assets/..%5c..%5csecret.txt",
    "/%00",
    "/index.html%00.txt",
)


@pytest.fixture
def dist_dir(tmp_path: Path) -> Path:
    """A fake built SPA inside a sub directory, with a secret next to it (outside dist)."""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>")
    (dist / "assets" / "app.js").write_text("js")
    (tmp_path / "secret.txt").write_text("secret")
    return dist


@pytest_asyncio.fixture
async def client(test_settings: Settings, dist_dir: Path) -> AsyncIterator[httpx.AsyncClient]:
    """Async client against the app with the fake dist mounted."""
    async with app_client(test_settings, dist_dir) as spa_client:
        yield spa_client


def app_client(test_settings: Settings, dist: Path | None) -> httpx.AsyncClient:
    """An async client for the real app factory, with WEB_DIST_DIR pointing at dist if given."""
    settings = test_settings
    # Without a dist directory the SPA is not mounted.
    if dist is not None:
        settings = test_settings.model_copy(update={"web_dist_dir": str(dist)})
    transport = httpx.ASGITransport(app=create_app(settings))
    return httpx.AsyncClient(transport=transport, base_url=TEST_ORIGIN)


async def test_spa_fallback_and_files(client: httpx.AsyncClient, dist_dir: Path) -> None:
    """Unknown non-API paths get index.html; real files are served as-is."""
    assert (await client.get("/jobs/123")).text == "<html>app</html>"
    assert (await client.get("/")).text == "<html>app</html>"
    assert (await client.get("/assets/app.js")).text == "js"


async def test_spa_traversal_never_escapes_dist(client: httpx.AsyncClient, dist_dir: Path) -> None:
    """No encoded traversal or NUL path may reveal files outside dist."""
    # Each hostile path must answer without leaking the secret.
    for path in TRAVERSAL_PATHS:
        response = await client.get(path)
        assert "secret" not in response.text, path
        assert response.status_code in (200, 400, 404), path


async def test_spa_api_paths_never_fall_back(client: httpx.AsyncClient, dist_dir: Path) -> None:
    """/api and /api/... unknown paths keep the JSON not_found error shape."""
    # Every unknown API path is a JSON 404, never index.html.
    for path in ("/api", "/api/", "/api/does-not-exist", "/api/does/not/exist"):
        response = await client.get(path)
        assert response.status_code == 404, path
        assert response.json()["error"]["code"] == "http.not_found", path
    # Look-alike prefixes are ordinary SPA routes.
    assert (await client.get("/apis")).text == "<html>app</html>"


async def test_unknown_api_paths_404_for_every_method(
    client: httpx.AsyncClient, dist_dir: Path
) -> None:
    """Writes to unknown API paths are 404 not_found, not 405 from the GET-only catch-all."""
    # Every verb must see the same JSON 404.
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        response = await client.request(method, "/api/does-not-exist")
        assert response.status_code == 404, method
        assert response.json()["error"]["code"] == "http.not_found", method


async def test_known_api_route_wrong_method_stays_405(
    client: httpx.AsyncClient, dist_dir: Path
) -> None:
    """GET on the POST-only login route keeps 405 with an Allow header."""
    response = await client.get("/api/auth/login")
    assert response.status_code == 405
    assert "POST" in response.headers["allow"]
    assert response.json()["error"]["code"] == "http.method_not_allowed"


async def test_spa_symlink_escape_not_served(client: httpx.AsyncClient, dist_dir: Path) -> None:
    """A symlink inside dist that points outside is not followed."""
    (dist_dir / "leak.txt").symlink_to(dist_dir.parent / "secret.txt")
    assert "secret" not in (await client.get("/leak.txt")).text


async def test_spa_double_slash_and_long_paths(client: httpx.AsyncClient, dist_dir: Path) -> None:
    """An absolute-looking path stays inside dist; an over-long path does not crash."""
    assert (await client.get("//etc/passwd")).text == "<html>app</html>"
    response = await client.get("/" + "a" * 5000)
    assert response.status_code in (200, 404, 414)
    assert "root:" not in response.text


async def test_spa_cache_headers(client: httpx.AsyncClient, dist_dir: Path) -> None:
    """Assets are long-cached and immutable; index.html is never cached."""
    assert "immutable" in (await client.get("/assets/app.js")).headers["cache-control"]
    assert (await client.get("/jobs/1")).headers["cache-control"] == "no-cache"
    assert (await client.get("/index.html")).headers["cache-control"] == "no-cache"


async def test_api_routes_still_win(client: httpx.AsyncClient) -> None:
    """The catch-all is registered last, so real API routes are not shadowed."""
    response = await client.get("/api/health")
    assert response.json() == {"status": "ok", "database": "ok"}


async def test_spa_not_mounted_without_dist_dir(test_settings: Settings) -> None:
    """Without WEB_DIST_DIR the app serves only the API."""
    async with app_client(test_settings, None) as client:
        assert (await client.get("/jobs/123")).status_code == 404
