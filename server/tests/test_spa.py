"""SPA serving: index fallback, traversal safety, API 404 shape and cache headers."""

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from openflow.core.config import Settings
from openflow.main import create_app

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


def app_client(test_settings: Settings, dist: Path) -> TestClient:
    """A test client for the real app factory with WEB_DIST_DIR pointing at dist."""
    settings = test_settings.model_copy(update={"web_dist_dir": str(dist)})
    return TestClient(create_app(settings))


def test_spa_fallback_and_files(test_settings: Settings, dist_dir: Path) -> None:
    """Unknown non-API paths get index.html; real files are served as-is."""
    client = app_client(test_settings, dist_dir)
    assert client.get("/jobs/123").text == "<html>app</html>"
    assert client.get("/").text == "<html>app</html>"
    assert client.get("/assets/app.js").text == "js"


def test_spa_traversal_never_escapes_dist(test_settings: Settings, dist_dir: Path) -> None:
    """No encoded traversal or NUL path may reveal files outside dist."""
    client = app_client(test_settings, dist_dir)
    # Each hostile path must answer without leaking the secret.
    for path in TRAVERSAL_PATHS:
        response = client.get(path)
        assert "secret" not in response.text, path
        assert response.status_code in (200, 400, 404), path


def test_spa_api_paths_never_fall_back(test_settings: Settings, dist_dir: Path) -> None:
    """/api and /api/... unknown paths keep the JSON not_found error shape."""
    client = app_client(test_settings, dist_dir)
    # Every unknown API path is a JSON 404, never index.html.
    for path in ("/api", "/api/", "/api/does-not-exist", "/api/does/not/exist"):
        response = client.get(path)
        assert response.status_code == 404, path
        assert response.json()["error"]["code"] == "not_found", path
    # Look-alike prefixes are ordinary SPA routes.
    assert client.get("/apis").text == "<html>app</html>"


def test_unknown_api_paths_404_for_every_method(test_settings: Settings, dist_dir: Path) -> None:
    """Writes to unknown API paths are 404 not_found, not 405 from the GET-only catch-all."""
    client = app_client(test_settings, dist_dir)
    # Every verb must see the same JSON 404.
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        response = client.request(method, "/api/does-not-exist")
        assert response.status_code == 404, method
        assert response.json()["error"]["code"] == "not_found", method


def test_known_api_route_wrong_method_stays_405(test_settings: Settings, dist_dir: Path) -> None:
    """GET on the POST-only login route keeps 405 with an Allow header."""
    client = app_client(test_settings, dist_dir)
    response = client.get("/api/auth/login")
    assert response.status_code == 405
    assert "POST" in response.headers["allow"]
    assert response.json()["error"]["code"] == "method_not_allowed"


def test_spa_symlink_escape_not_served(test_settings: Settings, dist_dir: Path) -> None:
    """A symlink inside dist that points outside is not followed."""
    (dist_dir / "leak.txt").symlink_to(dist_dir.parent / "secret.txt")
    client = app_client(test_settings, dist_dir)
    assert "secret" not in client.get("/leak.txt").text


def test_spa_double_slash_and_long_paths(test_settings: Settings, dist_dir: Path) -> None:
    """An absolute-looking path stays inside dist; an over-long path does not crash."""
    client = app_client(test_settings, dist_dir)
    assert client.get("//etc/passwd").text == "<html>app</html>"
    response = client.get("/" + "a" * 5000)
    assert response.status_code in (200, 404, 414)
    assert "root:" not in response.text


def test_spa_cache_headers(test_settings: Settings, dist_dir: Path) -> None:
    """Assets are long-cached and immutable; index.html is never cached."""
    client = app_client(test_settings, dist_dir)
    assert "immutable" in client.get("/assets/app.js").headers["cache-control"]
    assert client.get("/jobs/1").headers["cache-control"] == "no-cache"
    assert client.get("/index.html").headers["cache-control"] == "no-cache"


async def test_api_routes_still_win(test_settings: Settings, dist_dir: Path) -> None:
    """The catch-all is registered last, so real API routes are not shadowed."""
    settings = test_settings.model_copy(update={"web_dist_dir": str(dist_dir)})
    transport = httpx.ASGITransport(app=create_app(settings))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/health")
    assert response.json() == {"status": "ok", "database": "ok"}


def test_spa_not_mounted_without_dist_dir(test_settings: Settings) -> None:
    """Without WEB_DIST_DIR the app serves only the API."""
    client = TestClient(create_app(test_settings))
    assert client.get("/jobs/123").status_code == 404
