"""End-to-end tests of get_principal and require() through a test-only route."""

import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

import httpx
import pytest_asyncio
from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.authz import Principal, require
from openflow.core.config import Settings
from openflow.core.security import SESSION_COOKIE, hash_token
from openflow.main import create_app
from tests.conftest import TEST_ORIGIN


async def seed_session(
    owner_engine: AsyncEngine,
    grants: dict[str, str],
    expires_in: timedelta = timedelta(hours=1),
) -> tuple[str, UUID, UUID]:
    """Insert org, user, role, grants and a session; return the raw token, user id and org id."""
    org_id, user_id, role_id = uuid4(), uuid4(), uuid4()
    token = secrets.token_urlsafe(32)
    async with owner_engine.begin() as connection:
        # RLS is forced for the owner too, so bind the tenant for these inserts.
        await connection.execute(
            text("SELECT set_config('app.org_id', :org_id, true)"), {"org_id": str(org_id)}
        )
        await connection.execute(
            text("INSERT INTO orgs (id, name, slug) VALUES (:id, 'Acme', :slug)"),
            {"id": org_id, "slug": f"acme-{org_id}"},
        )
        await connection.execute(
            text(
                "INSERT INTO users (id, org_id, email, display_name, password_hash) "
                "VALUES (:id, :org_id, :email, 'Test User', 'x')"
            ),
            {"id": user_id, "org_id": org_id, "email": f"{user_id}@example.test"},
        )
        await connection.execute(
            text("INSERT INTO roles (id, org_id, key, name) VALUES (:id, :org_id, 'tester', 'T')"),
            {"id": role_id, "org_id": org_id},
        )
        await connection.execute(
            text("INSERT INTO user_roles (user_id, role_id, org_id) VALUES (:u, :r, :o)"),
            {"u": user_id, "r": role_id, "o": org_id},
        )
        for permission_key, scope in grants.items():
            await connection.execute(
                text(
                    "INSERT INTO role_grants (role_id, permission_key, org_id, scope) "
                    "VALUES (:r, :k, :o, :s)"
                ),
                {"r": role_id, "k": permission_key, "o": org_id, "s": scope},
            )
        await connection.execute(
            text(
                "INSERT INTO sessions (org_id, user_id, token_hash, expires_at) "
                "VALUES (:o, :u, :h, :e)"
            ),
            {
                "o": org_id,
                "u": user_id,
                "h": hash_token(token),
                "e": datetime.now(UTC) + expires_in,
            },
        )
    return token, user_id, org_id


@pytest_asyncio.fixture
async def principal_client(test_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """Client for an app with a test-only route guarded by require("job.view")."""
    app = create_app(test_settings)

    @app.get("/api/_test/principal")
    async def show_principal(
        principal: Annotated[Principal, Depends(require("job.view"))],
    ) -> dict[str, object]:
        """Echo the resolved principal."""
        return {
            "user_id": str(principal.user_id),
            "role_keys": sorted(principal.role_keys),
            "grants": dict(principal.grants),
        }

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url=TEST_ORIGIN,
        headers={"Origin": TEST_ORIGIN},
    ) as http_client:
        yield http_client
    await app.state.engine.dispose()


async def test_no_cookie_is_401(principal_client: httpx.AsyncClient) -> None:
    """Missing cookie yields 401 not_authenticated."""
    response = await principal_client.get("/api/_test/principal")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.not_authenticated"


async def test_unknown_token_is_401(principal_client: httpx.AsyncClient) -> None:
    """A cookie that matches no session yields the same 401."""
    principal_client.cookies.set(SESSION_COOKIE, "not-a-real-token")
    response = await principal_client.get("/api/_test/principal")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.not_authenticated"


async def test_valid_session_with_permission_is_200(
    principal_client: httpx.AsyncClient, owner_engine: AsyncEngine
) -> None:
    """A valid session with the permission passes; widest scope wins in the principal."""
    token, user_id, _ = await seed_session(
        owner_engine, {"job.view": "assigned", "job.edit": "own"}
    )
    principal_client.cookies.set(SESSION_COOKIE, token)
    response = await principal_client.get("/api/_test/principal")
    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] == str(user_id)
    assert body["role_keys"] == ["tester"]
    assert body["grants"] == {"job.view": "assigned", "job.edit": "own"}


async def test_last_seen_is_touched(
    principal_client: httpx.AsyncClient, owner_engine: AsyncEngine
) -> None:
    """Authenticating moves sessions.last_seen_at forward."""
    token, _, org_id = await seed_session(owner_engine, {"job.view": "all"})
    bind_tenant = text("SELECT set_config('app.org_id', :org_id, true)")
    async with owner_engine.begin() as connection:
        await connection.execute(bind_tenant, {"org_id": str(org_id)})
        await connection.execute(
            text("UPDATE sessions SET last_seen_at = now() - interval '1 day'")
        )
    principal_client.cookies.set(SESSION_COOKIE, token)
    assert (await principal_client.get("/api/_test/principal")).status_code == 200
    async with owner_engine.begin() as connection:
        await connection.execute(bind_tenant, {"org_id": str(org_id)})
        age_seconds = (
            await connection.execute(
                text("SELECT extract(epoch FROM now() - last_seen_at) FROM sessions")
            )
        ).scalar_one()
    assert age_seconds < 3600


async def test_missing_permission_is_403(
    principal_client: httpx.AsyncClient, owner_engine: AsyncEngine
) -> None:
    """A user lacking the key gets 403 missing_permission naming the key."""
    token, _, _ = await seed_session(owner_engine, {"job.edit": "all"})
    principal_client.cookies.set(SESSION_COOKIE, token)
    response = await principal_client.get("/api/_test/principal")
    assert response.status_code == 403
    error = response.json()["error"]
    assert error["code"] == "authz.missing_permission"
    assert error["details"] == {"permission": "job.view"}


async def test_expired_session_is_401(
    principal_client: httpx.AsyncClient, owner_engine: AsyncEngine
) -> None:
    """An expired session is rejected like an unknown one."""
    token, _, _ = await seed_session(owner_engine, {"job.view": "all"}, timedelta(hours=-1))
    principal_client.cookies.set(SESSION_COOKIE, token)
    response = await principal_client.get("/api/_test/principal")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.not_authenticated"
