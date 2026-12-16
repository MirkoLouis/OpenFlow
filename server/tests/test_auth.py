"""Login, logout, /me, session storage, rate limiting and role listing endpoints."""

import asyncio
import hashlib
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core.db import set_org_context
from openflow.core.permissions import REGISTRY
from openflow.core.security import SESSION_COOKIE
from tests.conftest import SeededUser


async def login(
    client: httpx.AsyncClient, user: SeededUser, password: str | None = None
) -> httpx.Response:
    """POST /api/auth/login with the seeded user's credentials (or a given password)."""
    return await client.post(
        "/api/auth/login",
        json={"username": user.username, "password": password or user.password},
    )


async def test_login_sets_cookie_and_me_works(client: httpx.AsyncClient, org_a: SeededUser) -> None:
    """Login sets an HttpOnly SameSite=lax cookie and /me then shows the owner."""
    response = await login(client, org_a)
    assert response.status_code == 200
    cookie_header = response.headers["set-cookie"].lower()
    assert f"{SESSION_COOKIE}=" in cookie_header
    assert "httponly" in cookie_header
    assert "samesite=lax" in cookie_header
    assert "path=/" in cookie_header
    assert f"max-age={12 * 3600}" in cookie_header
    assert "secure" not in cookie_header
    me_response = await client.get("/api/auth/me")
    assert me_response.status_code == 200
    body = me_response.json()
    assert body == response.json()["me"]
    assert body["roles"] == ["owner"]
    assert body["user"]["username"] == "a@x.test"
    assert body["org"]["slug"] == "org-a"
    assert set(body["permissions"]) == set(REGISTRY)


async def test_login_username_case_insensitive(
    client: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """The username is trimmed and matched case-insensitively."""
    response = await client.post(
        "/api/auth/login", json={"username": "  A@X.TEST ", "password": org_a.password}
    )
    assert response.status_code == 200


async def test_login_rejects_empty_fields(client: httpx.AsyncClient, org_a: SeededUser) -> None:
    """Blank username or empty password is a 422 validation error."""
    blank_username = await client.post("/api/auth/login", json={"username": "  ", "password": "x"})
    empty_password = await client.post(
        "/api/auth/login", json={"username": "a@x.test", "password": ""}
    )
    assert blank_username.status_code == 422
    assert empty_password.status_code == 422


async def test_bad_password_and_unknown_username_same_response(
    client: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """Wrong password and unknown username are indistinguishable."""
    wrong_password = await login(client, org_a, "not the password")
    unknown_username = await client.post(
        "/api/auth/login", json={"username": "nobody@x.test", "password": "whatever1"}
    )
    assert wrong_password.status_code == unknown_username.status_code == 401
    # Identical apart from the per-request id.
    bodies = [response.json()["error"] for response in (wrong_password, unknown_username)]
    for body in bodies:
        assert body.pop("request_id")
    assert bodies[0] == bodies[1]
    assert wrong_password.json()["error"]["code"] == "auth.invalid_credentials"
    assert "set-cookie" not in wrong_password.headers


async def test_inactive_user_cannot_login(
    client: httpx.AsyncClient, org_a: SeededUser, owner_session: AsyncSession
) -> None:
    """A deactivated user gets the same invalid_credentials answer."""
    await set_org_context(owner_session, org_a.org_id)
    await owner_session.execute(
        text("UPDATE users SET is_active = false WHERE id = :id"), {"id": org_a.user_id}
    )
    await owner_session.commit()
    response = await login(client, org_a)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.invalid_credentials"


async def test_expired_session_rejected(
    client: httpx.AsyncClient, org_a: SeededUser, owner_session: AsyncSession
) -> None:
    """A session whose expires_at passed no longer authenticates."""
    await login(client, org_a)
    await set_org_context(owner_session, org_a.org_id)
    await owner_session.execute(
        text("UPDATE sessions SET expires_at = :past"),
        {"past": datetime.now(UTC) - timedelta(minutes=1)},
    )
    await owner_session.commit()
    response = await client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.not_authenticated"


async def test_logout_revokes_session(
    client: httpx.AsyncClient, org_a: SeededUser, owner_session: AsyncSession
) -> None:
    """Logout answers 204, clears the cookie, deletes the row and audits; old cookie is dead."""
    await login(client, org_a)
    old_token = client.cookies[SESSION_COOKIE]
    response = await client.post("/api/auth/logout")
    assert response.status_code == 204
    assert f"{SESSION_COOKIE}=" in response.headers["set-cookie"]
    assert "max-age=0" in response.headers["set-cookie"].lower()
    client.cookies.set(SESSION_COOKIE, old_token)
    assert (await client.get("/api/auth/me")).status_code == 401
    await set_org_context(owner_session, org_a.org_id)
    remaining = (await owner_session.execute(text("SELECT count(*) FROM sessions"))).scalar_one()
    actions = (
        (
            await owner_session.execute(
                text("SELECT action FROM audit_log WHERE action LIKE 'auth.%'")
            )
        )
        .scalars()
        .all()
    )
    assert remaining == 0
    assert sorted(actions) == ["auth.login", "auth.logout"]


async def test_logout_without_cookie_is_noop(client: httpx.AsyncClient, org_a: SeededUser) -> None:
    """Logout with no cookie still answers 204."""
    response = await client.post("/api/auth/logout")
    assert response.status_code == 204


async def test_session_token_stored_hashed(
    client: httpx.AsyncClient, org_a: SeededUser, owner_session: AsyncSession
) -> None:
    """Only the SHA-256 of the 32-byte token is stored, never the raw value."""
    await login(client, org_a)
    raw_token = client.cookies[SESSION_COOKIE]
    await set_org_context(owner_session, org_a.org_id)
    stored = (await owner_session.execute(text("SELECT token_hash FROM sessions"))).scalar_one()
    assert bytes(stored) == hashlib.sha256(raw_token.encode()).digest()
    assert raw_token.encode() not in bytes(stored)
    assert len(raw_token) >= 43


async def test_rate_limit_after_five_failures(client: httpx.AsyncClient, org_a: SeededUser) -> None:
    """Five failures block the sixth attempt, even with the correct password."""
    for _ in range(5):
        assert (await login(client, org_a, "wrong password")).status_code == 401
    blocked = await login(client, org_a)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "auth.too_many_attempts"
    assert 1 <= int(blocked.headers["retry-after"]) <= 300


async def test_concurrent_failures_cannot_bypass_rate_limit(
    client: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """A burst of parallel wrong guesses admits at most max_attempts before 429s."""
    responses = await asyncio.gather(*(login(client, org_a, "wrong password") for _ in range(10)))
    statuses = sorted(response.status_code for response in responses)
    assert statuses == [401] * 5 + [429] * 5


async def test_successful_login_resets_failures(
    client: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """A success clears the counters so later failures start from zero."""
    for _ in range(4):
        await login(client, org_a, "wrong password")
    assert (await login(client, org_a)).status_code == 200
    for _ in range(4):
        assert (await login(client, org_a, "wrong password")).status_code == 401


async def test_me_permissions_include_scopes(
    client: httpx.AsyncClient, evaluator_a: SeededUser
) -> None:
    """/me returns each granted key with its scope."""
    await login(client, evaluator_a)
    body = (await client.get("/api/auth/me")).json()
    assert body["roles"] == ["evaluator"]
    assert body["permissions"]["application.view"] == "assigned"
    assert body["permissions"]["evaluation.view_own"] == "own"
    assert "role.manage" not in body["permissions"]


async def test_roles_endpoint_requires_role_manage(
    client: httpx.AsyncClient, evaluator_a: SeededUser
) -> None:
    """A user without role.manage gets 403 missing_permission on both catalog endpoints."""
    await login(client, evaluator_a)
    for path in ("/api/roles", "/api/permissions"):
        response = await client.get(path)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "authz.missing_permission"


async def test_permissions_catalog_grouped_by_area(
    client: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """The catalog lists every registry key once, grouped by area in registry order."""
    await login(client, org_a)
    areas = (await client.get("/api/permissions")).json()
    keys = [permission["key"] for area in areas for permission in area["permissions"]]
    assert keys == list(REGISTRY)
    first = areas[0]["permissions"][0]
    assert set(first) == {"key", "label", "description", "depends_on"}


async def test_org_a_user_cannot_see_org_b_roles(
    client: httpx.AsyncClient,
    org_a: SeededUser,
    org_b: SeededUser,
    owner_session: AsyncSession,
) -> None:
    """/api/roles lists only the caller's org roles, sorted by key, with grants."""
    await login(client, org_a)
    roles = (await client.get("/api/roles")).json()
    assert [role["key"] for role in roles] == [
        "evaluator",
        "hiring_manager",
        "hr_admin",
        "owner",
        "recruiter",
        "viewer",
    ]
    assert roles[3]["grants"]["role.manage"] == "all"
    await set_org_context(owner_session, org_b.org_id)
    org_b_role_ids = set(
        (await owner_session.execute(text("SELECT id::text FROM roles"))).scalars()
    )
    assert len(org_b_role_ids) == 6
    assert {role["id"] for role in roles}.isdisjoint(org_b_role_ids)


async def test_clear_cookie_attributes_match_set_cookie(
    client: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """The logout Set-Cookie uses the same path, HttpOnly and SameSite as login's."""
    login_cookie = (await login(client, org_a)).headers["set-cookie"].lower()
    logout_cookie = (await client.post("/api/auth/logout")).headers["set-cookie"].lower()
    for attribute in ("path=/", "httponly", "samesite=lax"):
        assert attribute in login_cookie
        assert attribute in logout_cookie


async def test_logout_with_expired_cookie_keeps_row_and_clears_cookie(
    client: httpx.AsyncClient, org_a: SeededUser, owner_session: AsyncSession
) -> None:
    """An expired session cannot be resolved: 204, cookie cleared, row untouched."""
    await login(client, org_a)
    await set_org_context(owner_session, org_a.org_id)
    await owner_session.execute(
        text("UPDATE sessions SET expires_at = :past"),
        {"past": datetime.now(UTC) - timedelta(minutes=1)},
    )
    await owner_session.commit()
    response = await client.post("/api/auth/logout")
    assert response.status_code == 204
    assert "max-age=0" in response.headers["set-cookie"].lower()
    await set_org_context(owner_session, org_a.org_id)
    rows = (await owner_session.execute(text("SELECT count(*) FROM sessions"))).scalar_one()
    assert rows == 1
