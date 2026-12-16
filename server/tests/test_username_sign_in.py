"""Signing in with a username: what is accepted, how attempts count and what the answer shows."""

from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.config import Settings
from openflow.core.db import session_factory_for, set_org_context
from openflow.main import create_app
from openflow.repositories import users as users_repository
from openflow.services import auth as auth_service
from openflow.services import login_challenge
from tests.conftest import (
    TEST_ORIGIN,
    TEST_PASSWORD,
    SeededUser,
    cached_test_password_hash,
    seed_user_with_role,
)
from tests.mfa_helpers import error_code, login, sign_in_with_mfa
from tests.test_mfa_reset import run_reset


async def seed_with_email(
    owner_engine: AsyncEngine, org_id: UUID, username: str, email: str
) -> SeededUser:
    """Commit a user without a role whose contact address differs from the username."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_id)
        user_id = await users_repository.insert_user(
            session,
            org_id=org_id,
            username=username,
            display_name="Ada",
            password_hash=cached_test_password_hash(),
            email=email,
        )
    return SeededUser(org_id, user_id, username)


async def post_login(client: httpx.AsyncClient, **body: Any) -> httpx.Response:
    """POST any body to the login route."""
    return await client.post("/api/auth/login", json=body)


async def test_login_with_a_carried_over_address(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Names from before the username format keep working, unusual characters included."""
    await seed_user_with_role(
        owner_engine, org_id=org_a.org_id, username="A+b@X.test", role_key="evaluator"
    )
    answer = await post_login(client, username="a+B@x.test", password=TEST_PASSWORD)
    assert answer.status_code == 200, answer.text


async def test_email_does_not_sign_in(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """The contact address is no second name for the account."""
    await seed_with_email(owner_engine, org_a.org_id, "ada", "ada@x.test")
    refused = await post_login(client, username="ada@x.test", password=TEST_PASSWORD)
    assert (refused.status_code, error_code(refused)) == (401, "auth.invalid_credentials")
    assert (await post_login(client, username="ada", password=TEST_PASSWORD)).status_code == 200


async def test_me_has_the_username_and_no_email(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """The page needs no address, so none is sent."""
    user = await seed_with_email(owner_engine, org_a.org_id, "ada", "ada@x.test")
    answer = await login(client, user)
    expected = {"id": str(user.user_id), "username": "ada", "display_name": "Ada"}
    assert answer.json()["me"]["user"] == expected
    assert "ada@x.test" not in answer.text


async def test_old_login_field_is_refused(client: httpx.AsyncClient, org_a: SeededUser) -> None:
    """The former field name is a plain validation error that repeats nothing."""
    answer = await post_login(client, email=org_a.username, password=org_a.password)
    assert answer.status_code == 422
    assert org_a.username not in answer.text and org_a.password not in answer.text


async def test_attempts_count_whatever_the_case(
    test_settings: Settings, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Another spelling or another address gives no extra guesses."""
    await seed_user_with_role(
        owner_engine, org_id=org_a.org_id, username="ada", role_key="evaluator"
    )
    app = create_app(test_settings)

    async def attempt(number: int, username: str) -> int:
        """One wrong password from an address of its own."""
        transport = httpx.ASGITransport(app=app, client=(f"10.0.0.{number}", 1234))
        async with httpx.AsyncClient(
            transport=transport, base_url=TEST_ORIGIN, headers={"Origin": TEST_ORIGIN}
        ) as client:
            return (await post_login(client, username=username, password="wrong")).status_code

    names = ["ada", "ADA", " ada ", "Ada", "aDA", "adA"]
    try:
        statuses = [await attempt(number, name) for number, name in enumerate(names)]
    finally:
        await app.state.engine.dispose()
    assert statuses == [401] * 5 + [429]


async def test_user_without_email_can_do_everything(
    cli_database_env: None,
    clients: Any,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
) -> None:
    """Sign-in, MFA setup, the account page and the reset command need no address."""
    user = await seed_user_with_role(
        owner_engine, org_id=org_a.org_id, username="ben", role_key="recruiter"
    )
    client = await clients()
    await sign_in_with_mfa(client, user)
    assert (await client.get("/api/auth/mfa")).json()["enabled"] is True
    result = await run_reset(" BEN ")
    assert result.exit_code == 0, result.output
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_authenticator_entry_shows_the_username(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The entry in the app is labelled with what the person signs in with."""
    user = await seed_user_with_role(
        owner_engine, org_id=org_a.org_id, username="ben", role_key="recruiter"
    )
    labels: list[str] = []

    def record(_secret: str, label: str) -> str:
        """Stand in for the QR picture and remember its label."""
        labels.append(label)
        return "data:image/svg+xml;base64,"

    monkeypatch.setattr(login_challenge, "qr_data_uri", record)
    assert (await login(await clients(), user)).json()["status"] == "mfa_setup"
    assert labels == ["ben"]


def test_failure_keys_are_per_username() -> None:
    """One key per name, however it is typed, and one per address."""
    assert auth_service.failure_keys(" Ada ", "10.0.0.1") == ["user:ada", "ip:10.0.0.1"]
