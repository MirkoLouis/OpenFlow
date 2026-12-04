"""Health endpoint, request id echo and error shape of unknown routes."""

import httpx


async def test_health_ok(client: httpx.AsyncClient) -> None:
    """Health returns ok for app and database and echoes a generated request id."""
    response = await client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
    assert response.headers["X-Request-ID"]


async def test_request_id_is_echoed(client: httpx.AsyncClient) -> None:
    """A caller supplied X-Request-ID is returned unchanged."""
    response = await client.get("/api/health", headers={"X-Request-ID": "abc-123"})
    assert response.headers["X-Request-ID"] == "abc-123"


async def test_unknown_route_uses_error_shape(client: httpx.AsyncClient) -> None:
    """Unknown routes produce the standard error envelope."""
    response = await client.get("/api/nope")
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "http.not_found"
    assert set(body["error"]) == {
        "code",
        "message",
        "details",
        "kind",
        "retryable",
        "origin",
        "request_id",
    }


async def test_method_not_allowed_uses_error_shape(client: httpx.AsyncClient) -> None:
    """HTTP 405 maps to method_not_allowed in the error envelope."""
    response = await client.post("/api/health")
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "http.method_not_allowed"


async def test_hostile_request_id_is_replaced(client: httpx.AsyncClient) -> None:
    """An id with disallowed characters or excess length is replaced by a fresh UUID."""
    # Each hostile value must come back replaced, never echoed.
    for hostile in ["bad id with spaces", "x" * 129, "semi;colon"]:
        response = await client.get("/api/health", headers={"X-Request-ID": hostile})
        returned = response.headers["X-Request-ID"]
        assert returned != hostile
        assert len(returned) == 36
