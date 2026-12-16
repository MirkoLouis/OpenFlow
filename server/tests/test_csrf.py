"""Origin check for cookie-authenticated state-changing requests."""

import httpx

from openflow.core.security import LOGIN_CHALLENGE_COOKIE, SESSION_COOKIE
from tests.conftest import TEST_ORIGIN, SeededUser


async def logged_in_without_origin(client_no_origin: httpx.AsyncClient, user: SeededUser) -> None:
    """Log in (allowed without Origin since no cookie exists yet)."""
    response = await client_no_origin.post(
        "/api/auth/login", json={"username": user.username, "password": user.password}
    )
    assert response.status_code == 200


async def test_login_without_cookie_needs_no_origin(
    client_no_origin: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """Login itself works without an Origin header because no session cookie is sent."""
    await logged_in_without_origin(client_no_origin, org_a)


async def test_post_without_origin_rejected_when_cookie(
    client_no_origin: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """A cookie-carrying POST without Origin is a 403 bad_origin carrying a request id."""
    await logged_in_without_origin(client_no_origin, org_a)
    response = await client_no_origin.post("/api/auth/logout")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "request.bad_origin"
    assert response.json()["error"]["details"] is None
    assert response.headers["x-request-id"]


async def test_post_with_foreign_origin_rejected(
    client_no_origin: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """An Origin outside ALLOWED_ORIGINS is rejected, including the literal "null"."""
    await logged_in_without_origin(client_no_origin, org_a)
    for origin in ("http://evil.test", "null", f"{TEST_ORIGIN}.evil.test"):
        response = await client_no_origin.post("/api/auth/logout", headers={"Origin": origin})
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "request.bad_origin"


async def test_post_with_allowed_origin_passes(
    client_no_origin: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """An allowed Origin lets the request through."""
    await logged_in_without_origin(client_no_origin, org_a)
    response = await client_no_origin.post("/api/auth/logout", headers={"Origin": TEST_ORIGIN})
    assert response.status_code == 204


async def test_safe_methods_skip_origin_check(
    client_no_origin: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """GET with a cookie and no Origin is fine."""
    await logged_in_without_origin(client_no_origin, org_a)
    assert (await client_no_origin.get("/api/auth/me")).status_code == 200
    assert client_no_origin.cookies[SESSION_COOKIE]


async def test_post_without_cookie_skips_origin_check(client_no_origin: httpx.AsyncClient) -> None:
    """Without a session cookie there is no ambient credential to protect."""
    response = await client_no_origin.post("/api/auth/logout")
    assert response.status_code == 204


async def test_similarly_named_cookie_does_not_trigger_check(
    client_no_origin: httpx.AsyncClient,
) -> None:
    """A cookie that merely ends with the session cookie name is not the session cookie."""
    client_no_origin.cookies.set(f"x{SESSION_COOKIE}", "value")
    response = await client_no_origin.post("/api/auth/logout")
    assert response.status_code == 204


async def test_challenge_cookie_alone_triggers_the_origin_check(
    client_no_origin: httpx.AsyncClient,
) -> None:
    """A login challenge cookie finishes a sign-in, so it needs an allowed Origin too."""
    client_no_origin.cookies.set(LOGIN_CHALLENGE_COOKIE, "token", path="/api/auth")
    for route in ("/api/auth/mfa/verify", "/api/auth/mfa/setup", "/api/auth/login"):
        # No Origin header, then a foreign one.
        for headers in ({}, {"Origin": "http://evil.test"}):
            response = await client_no_origin.post(route, json={"code": "123456"}, headers=headers)
            assert response.status_code == 403, route
            assert response.json()["error"]["code"] == "request.bad_origin"
    # An allowed Origin gets past the check (the challenge itself is unknown).
    allowed = await client_no_origin.post(
        "/api/auth/mfa/verify", json={"code": "123456"}, headers={"Origin": TEST_ORIGIN}
    )
    assert allowed.status_code == 401
    assert allowed.json()["error"]["code"] == "auth.login_challenge_invalid"
