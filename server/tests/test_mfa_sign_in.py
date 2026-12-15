"""Sign-in with a second step: setup, code, and everything a challenge must not allow."""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pyotp
import pytest
import pytest_asyncio
import structlog.testing
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.config import Settings
from openflow.core.db import session_factory_for, set_org_context
from openflow.core.mfa_secrets import (
    SecretCipher,
    matched_time_step,
    new_encryption_key,
    new_totp_secret,
)
from openflow.core.security import LOGIN_CHALLENGE_COOKIE, SESSION_COOKIE
from openflow.main import create_app
from openflow.services import mfa as mfa_service
from tests.conftest import TEST_ORIGIN, SeededUser, seed_user_with_role

# The server's clock for matching codes; tests take codes for explicit offsets from it, so
# no test depends on when a 30 second step ends.
FIXED_NOW = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
STEP_SECONDS = 30
OWNER_EMAIL = "a@x.test"


def code_for(secret: str, steps: int = 0) -> str:
    """The code PyOTP shows `steps` time steps after the fixed server time."""
    return pyotp.TOTP(secret).at(FIXED_NOW + timedelta(seconds=steps * STEP_SECONDS))


def wrong_code(secret: str) -> str:
    """A six digit code that matches none of the accepted steps."""
    accepted = {code_for(secret, steps) for steps in range(-3, 4)}
    # A fixed, unremarkable start; the loop only guards against the one-in-a-million clash.
    candidate = 135790
    while f"{candidate:06d}" in accepted:
        candidate += 1
    return f"{candidate:06d}"


@pytest.fixture
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the service match codes against FIXED_NOW instead of the wall clock."""
    monkeypatch.setattr(
        mfa_service,
        "matched_time_step",
        lambda secret, code: matched_time_step(secret, code, at=FIXED_NOW),
    )


@asynccontextmanager
async def client_with(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """A same-origin client on a fresh app built from the settings."""
    app = create_app(settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=TEST_ORIGIN,
        headers={"Origin": TEST_ORIGIN},
    ) as http_client:
        yield http_client
    await app.state.engine.dispose()


@pytest.fixture
def mfa_settings(test_settings: Settings) -> Settings:
    """The test settings with the second factor required."""
    return test_settings.model_copy(update={"mfa_required": True})


@pytest_asyncio.fixture
async def mfa_client(
    mfa_settings: Settings, frozen_clock: None
) -> AsyncIterator[httpx.AsyncClient]:
    """A client on an app that requires MFA for privileged users."""
    async with client_with(mfa_settings) as http_client:
        yield http_client


@pytest_asyncio.fixture
async def second_client(mfa_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """A second browser (own cookies) on its own app instance."""
    async with client_with(mfa_settings) as http_client:
        yield http_client


@pytest_asyncio.fixture
async def hr_admin_a(owner_engine: AsyncEngine, org_a: SeededUser) -> SeededUser:
    """A second privileged user of org A."""
    return await seed_user_with_role(
        owner_engine, org_id=org_a.org_id, email="hr@x.test", role_key="hr_admin"
    )


async def rows(
    owner_engine: AsyncEngine, tenant_id: UUID, statement: str, **params: Any
) -> list[Any]:
    """Run a statement as the owner inside the org's tenant context and return its rows."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, tenant_id)
        result = await session.execute(text(statement), params)
        return list(result.all()) if result.returns_rows else []


async def login(client: httpx.AsyncClient, user: SeededUser) -> httpx.Response:
    """POST the user's credentials to /api/auth/login."""
    return await client.post(
        "/api/auth/login", json={"email": user.email, "password": user.password}
    )


async def post_code(client: httpx.AsyncClient, route: str, code: str) -> httpx.Response:
    """POST a code to /api/auth/mfa/<route>."""
    return await client.post(f"/api/auth/mfa/{route}", json={"code": code})


def challenge_token(client: httpx.AsyncClient) -> str:
    """The raw login challenge cookie the client holds."""
    token = client.cookies.get(LOGIN_CHALLENGE_COOKIE)
    assert token, "no login challenge cookie"
    return token


def error_code(response: httpx.Response) -> str:
    """The taxonomy code of an error response."""
    return response.json()["error"]["code"]


async def enroll_with_codes(
    client: httpx.AsyncClient, user: SeededUser, setup_steps: int = -1
) -> tuple[str, list[str]]:
    """Sign in, confirm setup (spending an early step), sign out; return secret and codes."""
    password_step = await login(client, user)
    assert password_step.json()["status"] == "mfa_setup", password_step.text
    secret = password_step.json()["secret"]
    confirmed = await post_code(client, "setup", code_for(secret, setup_steps))
    assert confirmed.status_code == 200, confirmed.text
    assert (await client.post("/api/auth/logout")).status_code == 204
    return secret, confirmed.json()["recovery_codes"]


async def enroll(client: httpx.AsyncClient, user: SeededUser, setup_steps: int = -1) -> str:
    """Sign in, confirm setup (spending an early step), sign out; return the secret."""
    secret, _ = await enroll_with_codes(client, user, setup_steps)
    return secret


async def test_password_alone_opens_nothing(
    mfa_client: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """A required but not set up account gets only setup material, never a session."""
    response = await login(mfa_client, org_a)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"status", "secret", "qr_data_uri"}
    assert body["status"] == "mfa_setup"
    assert body["qr_data_uri"].startswith("data:image/svg+xml")
    assert SESSION_COOKIE not in mfa_client.cookies
    assert LOGIN_CHALLENGE_COOKIE in mfa_client.cookies
    # Nothing that needs a session opens, whether it needs MFA or not.
    for path in ("/api/auth/me", "/api/jobs", "/api/roles"):
        assert (await mfa_client.get(path)).status_code == 401, path


async def test_setup_signs_in_and_returns_ten_codes(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Confirming setup opens a verified session, ten codes and two audit rows."""
    secret = (await login(mfa_client, org_a)).json()["secret"]
    response = await post_code(mfa_client, "setup", code_for(secret))
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"me", "recovery_codes"}
    assert len(body["recovery_codes"]) == 10
    assert len(set(body["recovery_codes"])) == 10
    assert body["me"]["user"]["email"] == OWNER_EMAIL
    assert SESSION_COOKIE in mfa_client.cookies
    # The challenge cookie is gone once a session exists.
    assert LOGIN_CHALLENGE_COOKIE not in mfa_client.cookies
    assert (await mfa_client.get("/api/roles")).status_code == 200
    audit = await rows(
        owner_engine,
        org_a.org_id,
        "SELECT action, data FROM audit_log WHERE action IN ('auth.mfa_enabled', 'auth.login')",
    )
    assert {row.action for row in audit} == {"auth.mfa_enabled", "auth.login"}
    logins = [row.data for row in audit if row.action == "auth.login"]
    assert logins == [{"second_factor": "totp"}]
    sessions = await rows(owner_engine, org_a.org_id, "SELECT mfa_verified_at FROM sessions")
    assert len(sessions) == 1 and sessions[0].mfa_verified_at is not None


async def test_enrolled_user_needs_a_code(mfa_client: httpx.AsyncClient, org_a: SeededUser) -> None:
    """After setup the password step answers only mfa_code, and a code opens the session."""
    secret = await enroll(mfa_client, org_a)
    response = await login(mfa_client, org_a)
    assert response.json() == {"status": "mfa_code"}
    assert SESSION_COOKIE not in mfa_client.cookies
    assert (await mfa_client.get("/api/auth/me")).status_code == 401
    verified = await post_code(mfa_client, "verify", code_for(secret, 1))
    assert verified.status_code == 200
    assert verified.json()["user"]["email"] == OWNER_EMAIL
    assert (await mfa_client.get("/api/auth/me")).status_code == 200
    assert LOGIN_CHALLENGE_COOKIE not in mfa_client.cookies


async def test_account_with_authenticator_is_asked_when_not_required(
    client: httpx.AsyncClient,
    test_settings: Settings,
    owner_engine: AsyncEngine,
    evaluator_a: SeededUser,
    frozen_clock: None,
) -> None:
    """An account that set MFA up gets a code step even with MFA_REQUIRED=false."""
    secret = new_totp_secret()
    cipher = SecretCipher(test_settings.mfa_encryption_keys.get_secret_value())
    await rows(
        owner_engine,
        evaluator_a.org_id,
        "INSERT INTO mfa_credentials (org_id, user_id, secret, last_time_step) "
        "VALUES (:org_id, :user_id, :secret, 0)",
        org_id=evaluator_a.org_id,
        user_id=evaluator_a.user_id,
        secret=cipher.encrypt(evaluator_a.user_id, secret),
    )
    assert (await login(client, evaluator_a)).json() == {"status": "mfa_code"}
    assert (await post_code(client, "verify", code_for(secret))).status_code == 200


async def test_wrong_setup_code_keeps_the_challenge(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A wrong setup code stores nothing and leaves the challenge usable."""
    secret = (await login(mfa_client, org_a)).json()["secret"]
    wrong = await post_code(mfa_client, "setup", wrong_code(secret))
    assert wrong.status_code == 401
    assert error_code(wrong) == "auth.mfa_invalid_code"
    assert await rows(owner_engine, org_a.org_id, "SELECT 1 FROM mfa_credentials") == []
    assert len(await rows(owner_engine, org_a.org_id, "SELECT 1 FROM login_challenges")) == 1
    assert (await post_code(mfa_client, "setup", code_for(secret))).status_code == 200


async def test_wrong_code_keeps_the_challenge(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A wrong code consumes nothing and does not move the stored time step."""
    secret = await enroll(mfa_client, org_a)
    await login(mfa_client, org_a)
    before = await rows(owner_engine, org_a.org_id, "SELECT last_time_step FROM mfa_credentials")
    wrong = await post_code(mfa_client, "verify", wrong_code(secret))
    assert wrong.status_code == 401
    assert error_code(wrong) == "auth.mfa_invalid_code"
    assert SESSION_COOKIE not in mfa_client.cookies
    after = await rows(owner_engine, org_a.org_id, "SELECT last_time_step FROM mfa_credentials")
    assert after == before
    assert len(await rows(owner_engine, org_a.org_id, "SELECT 1 FROM login_challenges")) == 1
    assert (await post_code(mfa_client, "verify", code_for(secret))).status_code == 200


async def test_code_works_once(mfa_client: httpx.AsyncClient, org_a: SeededUser) -> None:
    """The setup code and an accepted code are both refused at the next sign-in."""
    secret = await enroll(mfa_client, org_a, setup_steps=-1)
    await login(mfa_client, org_a)
    # The step that confirmed setup is spent.
    replayed_setup = await post_code(mfa_client, "verify", code_for(secret, -1))
    assert error_code(replayed_setup) == "auth.mfa_invalid_code"
    assert (await post_code(mfa_client, "verify", code_for(secret, 0))).status_code == 200
    await mfa_client.post("/api/auth/logout")
    await login(mfa_client, org_a)
    # The step that opened the last session is spent too; a later one still works.
    replay = await post_code(mfa_client, "verify", code_for(secret, 0))
    assert error_code(replay) == "auth.mfa_invalid_code"
    assert (await post_code(mfa_client, "verify", code_for(secret, 1))).status_code == 200


async def test_two_simultaneous_requests_open_one_session(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A double click opens one session; the loser is a timed out challenge, not a guess."""
    secret = await enroll(mfa_client, org_a)
    await login(mfa_client, org_a)
    first, second = await asyncio.gather(
        post_code(mfa_client, "verify", code_for(secret)),
        post_code(mfa_client, "verify", code_for(secret)),
    )
    assert sorted([first.status_code, second.status_code]) == [200, 401]
    loser = first if first.status_code == 401 else second
    assert error_code(loser) == "auth.login_challenge_invalid"
    assert len(await rows(owner_engine, org_a.org_id, "SELECT 1 FROM sessions")) == 1
    credential = await rows(
        owner_engine, org_a.org_id, "SELECT failed_attempts FROM mfa_credentials"
    )
    assert credential[0].failed_attempts == 0


async def test_two_simultaneous_setups_make_one_credential(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Confirming twice at once creates one credential, one set of codes and one session."""
    secret = (await login(mfa_client, org_a)).json()["secret"]
    first, second = await asyncio.gather(
        post_code(mfa_client, "setup", code_for(secret)),
        post_code(mfa_client, "setup", code_for(secret)),
    )
    assert sorted([first.status_code, second.status_code]) == [200, 401]
    loser = first if first.status_code == 401 else second
    assert error_code(loser) == "auth.login_challenge_invalid"
    assert len(await rows(owner_engine, org_a.org_id, "SELECT 1 FROM mfa_credentials")) == 1
    assert len(await rows(owner_engine, org_a.org_id, "SELECT 1 FROM sessions")) == 1
    assert len(await rows(owner_engine, org_a.org_id, "SELECT 1 FROM mfa_recovery_codes")) == 10
    enabled = await rows(
        owner_engine, org_a.org_id, "SELECT 1 FROM audit_log WHERE action = 'auth.mfa_enabled'"
    )
    assert len(enabled) == 1


async def test_expired_used_missing_and_replaced_challenges(
    mfa_client: httpx.AsyncClient,
    second_client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
) -> None:
    """Every way a challenge can be unusable gives the same answer."""
    secret = await enroll(mfa_client, org_a)

    # Missing: no cookie at all.
    missing = await post_code(second_client, "verify", code_for(secret))
    assert error_code(missing) == "auth.login_challenge_invalid"

    # Expired.
    await login(mfa_client, org_a)
    await rows(
        owner_engine,
        org_a.org_id,
        "UPDATE login_challenges SET expires_at = now() - interval '1 second'",
    )
    expired = await post_code(mfa_client, "verify", code_for(secret))
    assert (expired.status_code, error_code(expired)) == (401, "auth.login_challenge_invalid")

    # Replaced: the second browser signs in as the same user.
    await login(mfa_client, org_a)
    first_token = challenge_token(mfa_client)
    await login(second_client, org_a)
    second_token = challenge_token(second_client)
    mfa_client.cookies.set(LOGIN_CHALLENGE_COOKIE, first_token, path="/api/auth")
    replaced = await post_code(mfa_client, "verify", code_for(secret))
    assert error_code(replaced) == "auth.login_challenge_invalid"
    # The newer challenge still works, and then its token is used up.
    assert (await post_code(second_client, "verify", code_for(secret, 1))).status_code == 200
    second_client.cookies.set(LOGIN_CHALLENGE_COOKIE, second_token, path="/api/auth")
    used = await post_code(second_client, "verify", code_for(secret, 1))
    assert error_code(used) == "auth.login_challenge_invalid"


async def test_challenge_of_another_user_uses_that_users_secret(
    mfa_client: httpx.AsyncClient,
    second_client: httpx.AsyncClient,
    org_a: SeededUser,
    hr_admin_a: SeededUser,
) -> None:
    """A code from one user's authenticator never finishes another user's sign-in."""
    secret_a = await enroll(mfa_client, org_a)
    secret_b = await enroll(second_client, hr_admin_a)
    await login(second_client, hr_admin_a)
    wrong = await post_code(second_client, "verify", code_for(secret_a, 1))
    assert error_code(wrong) == "auth.mfa_invalid_code"
    assert (await post_code(second_client, "verify", code_for(secret_b, 1))).status_code == 200
    assert (await second_client.get("/api/auth/me")).json()["user"]["email"] == hr_admin_a.email


async def test_challenge_fits_only_its_purpose(
    mfa_client: httpx.AsyncClient,
    second_client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    hr_admin_a: SeededUser,
) -> None:
    """A setup challenge is refused on /verify and a code challenge on /setup."""
    # A setup challenge on /verify.
    secret = (await login(mfa_client, org_a)).json()["secret"]
    on_verify = await post_code(mfa_client, "verify", code_for(secret))
    assert error_code(on_verify) == "auth.login_challenge_invalid"
    assert await rows(owner_engine, org_a.org_id, "SELECT 1 FROM mfa_credentials") == []

    # A code challenge on /setup must not replace the authenticator.
    own_secret = await enroll(second_client, hr_admin_a)
    await login(second_client, hr_admin_a)
    query = "SELECT secret FROM mfa_credentials WHERE user_id = :user_id"
    before = await rows(owner_engine, org_a.org_id, query, user_id=hr_admin_a.user_id)
    on_setup = await post_code(second_client, "setup", code_for(own_secret, 1))
    assert error_code(on_setup) == "auth.login_challenge_invalid"
    after = await rows(owner_engine, org_a.org_id, query, user_id=hr_admin_a.user_id)
    assert after == before


async def test_setup_is_refused_when_an_authenticator_exists_by_then(
    mfa_client: httpx.AsyncClient,
    mfa_settings: Settings,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
) -> None:
    """A setup challenge cannot replace a credential that appeared after it was issued."""
    secret = (await login(mfa_client, org_a)).json()["secret"]
    cipher = SecretCipher(mfa_settings.mfa_encryption_keys.get_secret_value())
    stored = cipher.encrypt(org_a.user_id, new_totp_secret())
    await rows(
        owner_engine,
        org_a.org_id,
        "INSERT INTO mfa_credentials (org_id, user_id, secret, last_time_step) "
        "VALUES (:org_id, :user_id, :secret, 0)",
        org_id=org_a.org_id,
        user_id=org_a.user_id,
        secret=stored,
    )
    response = await post_code(mfa_client, "setup", code_for(secret))
    assert error_code(response) == "auth.login_challenge_invalid"
    after = await rows(owner_engine, org_a.org_id, "SELECT secret FROM mfa_credentials")
    assert [row.secret for row in after] == [stored]
    assert SESSION_COOKIE not in mfa_client.cookies


@pytest.mark.parametrize("route", ["setup", "verify"])
async def test_deactivated_user_cannot_finish(
    route: str,
    mfa_client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
) -> None:
    """A user deactivated after the password step gets a timed out challenge, never a session."""
    if route == "setup":
        secret = (await login(mfa_client, org_a)).json()["secret"]
    else:
        secret = await enroll(mfa_client, org_a)
        await login(mfa_client, org_a)
    await rows(owner_engine, org_a.org_id, "UPDATE users SET is_active = false")
    response = await post_code(mfa_client, route, code_for(secret, 1))
    assert error_code(response) == "auth.login_challenge_invalid"
    assert SESSION_COOKIE not in mfa_client.cookies
    assert await rows(owner_engine, org_a.org_id, "SELECT 1 FROM sessions") == []


async def test_optional_user_signs_in_directly(
    mfa_client: httpx.AsyncClient, evaluator_a: SeededUser
) -> None:
    """A user whose grants need no second factor gets a session at once."""
    response = await login(mfa_client, evaluator_a)
    body = response.json()
    assert body["status"] == "signed_in"
    assert body["me"]["user"]["email"] == evaluator_a.email
    assert SESSION_COOKIE in mfa_client.cookies
    assert LOGIN_CHALLENGE_COOKIE not in mfa_client.cookies
    assert (await mfa_client.get("/api/auth/me")).status_code == 200


async def test_challenge_lifetimes(
    mfa_client: httpx.AsyncClient,
    second_client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    hr_admin_a: SeededUser,
) -> None:
    """Setup lasts 15 minutes, a code 5; the cookie is HttpOnly and limited to /api/auth."""
    setup = await login(mfa_client, org_a)
    span_query = "SELECT expires_at - created_at AS span FROM login_challenges"
    lifetime = await rows(owner_engine, org_a.org_id, span_query)
    assert lifetime[0].span == timedelta(minutes=15)
    header = setup.headers["set-cookie"].lower()
    assert f"{LOGIN_CHALLENGE_COOKIE}=" in header
    assert "max-age=900" in header
    assert "path=/api/auth" in header
    assert "httponly" in header
    assert "samesite=strict" in header

    await enroll(second_client, hr_admin_a)
    code = await login(second_client, hr_admin_a)
    lifetime = await rows(
        owner_engine,
        org_a.org_id,
        span_query + " WHERE user_id = :user_id",
        user_id=hr_admin_a.user_id,
    )
    assert lifetime[0].span == timedelta(minutes=5)
    header = code.headers["set-cookie"].lower()
    assert "max-age=300" in header
    assert "path=/api/auth" in header
    assert "httponly" in header
    # A challenge never carries the session cookie.
    assert SESSION_COOKIE not in header


async def test_nothing_secret_is_stored_or_logged(
    mfa_client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
) -> None:
    """Token, secret and codes appear nowhere in tables, audit data or the log output."""
    with structlog.testing.capture_logs() as events:
        password_step = await login(mfa_client, org_a)
        secret = password_step.json()["secret"]
        token = challenge_token(mfa_client)
        wrong = wrong_code(secret)
        assert (await post_code(mfa_client, "setup", wrong)).status_code == 401
        good_code = code_for(secret)
        setup = await post_code(mfa_client, "setup", good_code)
    recovery_codes = setup.json()["recovery_codes"]
    session_token = mfa_client.cookies.get(SESSION_COOKIE)
    assert session_token

    needles = [token, secret, wrong, good_code, session_token, *recovery_codes]
    # Binary and text columns only: timestamps and ids cannot hold a secret.
    for table in ("login_challenges", "mfa_credentials", "mfa_recovery_codes", "sessions"):
        for row in await rows(owner_engine, org_a.org_id, f"SELECT * FROM {table}"):  # noqa: S608
            for value in row:
                if not isinstance(value, bytes | str):
                    continue
                haystack = bytes(value) if isinstance(value, bytes) else value.encode()
                for needle in needles:
                    assert needle.encode() not in haystack, table
    for row in await rows(owner_engine, org_a.org_id, "SELECT data::text AS data FROM audit_log"):
        for needle in needles:
            assert needle not in (row.data or "")
    # The wrong code was logged as a warning, so the capture works and is not empty.
    assert any(event.get("code") == "auth.mfa_invalid_code" for event in events)
    for event in events:
        logged = str({key: value for key, value in event.items() if key != "timestamp"})
        for needle in needles:
            assert needle not in logged


async def test_responses_are_not_cached(mfa_client: httpx.AsyncClient, org_a: SeededUser) -> None:
    """Every answer of the three routes says no-store: success, returned and raised errors."""
    seen: dict[str, httpx.Response] = {}
    seen["login wrong password"] = await mfa_client.post(
        "/api/auth/login", json={"email": org_a.email, "password": "wrong password"}
    )
    seen["login invalid body"] = await mfa_client.post("/api/auth/login", json={})
    seen["verify without challenge"] = await post_code(mfa_client, "verify", "123456")
    seen["setup without challenge"] = await post_code(mfa_client, "setup", "123456")
    seen["login setup"] = await login(mfa_client, org_a)
    secret = seen["login setup"].json()["secret"]
    seen["setup invalid body"] = await mfa_client.post("/api/auth/mfa/setup", json={"code": ""})
    seen["setup wrong code"] = await post_code(mfa_client, "setup", wrong_code(secret))
    seen["verify wrong purpose"] = await post_code(mfa_client, "verify", code_for(secret))
    seen["foreign origin"] = await mfa_client.post(
        "/api/auth/mfa/verify", json={"code": "123456"}, headers={"Origin": "http://evil.test"}
    )
    seen["setup ok"] = await post_code(mfa_client, "setup", code_for(secret))
    await mfa_client.post("/api/auth/logout")
    seen["login code"] = await login(mfa_client, org_a)
    seen["verify wrong code"] = await post_code(mfa_client, "verify", wrong_code(secret))
    seen["verify ok"] = await post_code(mfa_client, "verify", code_for(secret, 1))
    # The cases above really exercise a returned error, a raised one and a middleware one.
    assert seen["verify wrong code"].status_code == 401
    assert error_code(seen["verify wrong code"]) == "auth.mfa_invalid_code"
    assert error_code(seen["verify without challenge"]) == "auth.login_challenge_invalid"
    assert error_code(seen["foreign origin"]) == "request.bad_origin"
    assert seen["verify ok"].status_code == 200
    for name, response in seen.items():
        assert response.headers.get("cache-control") == "no-store", name


async def test_real_clock_accepts_the_current_code(
    mfa_settings: Settings, org_a: SeededUser
) -> None:
    """Without the frozen clock, a code for now and one a step later both work."""
    async with client_with(mfa_settings) as client:
        secret = (await login(client, org_a)).json()["secret"]
        totp = pyotp.TOTP(secret)
        assert (await post_code(client, "setup", totp.now())).status_code == 200
        await client.post("/api/auth/logout")
        await login(client, org_a)
        # One step ahead is inside the tolerance whichever side of a step boundary we are on.
        later = totp.at(time.time() + STEP_SECONDS)
        assert (await post_code(client, "verify", later)).status_code == 200


@pytest.mark.parametrize(
    ("route", "body", "field"),
    [
        ("setup", {"code": "9" * 65}, "code"),
        ("verify", {"code": "9" * 65}, "code"),
        ("setup", {"code": 98765432}, "code"),
        ("verify", {"code": 98765432}, "code"),
        ("login", {"email": "a@x.test", "password": "pw-" + "y" * 1100}, "password"),
    ],
)
async def test_invalid_input_is_not_echoed(
    route: str, body: dict[str, Any], field: str, mfa_client: httpx.AsyncClient
) -> None:
    """A 422 names the field but never carries the submitted value."""
    path = "/api/auth/login" if route == "login" else f"/api/auth/mfa/{route}"
    response = await mfa_client.post(path, json=body)
    assert response.status_code == 422
    assert error_code(response) == "request.validation_error"
    errors = response.json()["error"]["details"]["errors"]
    assert any(item["loc"][-1] == field for item in errors)
    for value in body.values():
        assert str(value) not in response.text


async def test_setup_challenge_of_an_enrolled_user_is_refused_on_verify(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Only the purpose check stops a setup challenge from opening a session on /verify."""
    secret = await enroll(mfa_client, org_a)
    await login(mfa_client, org_a)
    # The user has a credential and a live challenge of the wrong purpose.
    await rows(
        owner_engine,
        org_a.org_id,
        "UPDATE login_challenges SET purpose = 'setup', pending_secret = :pending",
        pending=b"unused",
    )
    response = await post_code(mfa_client, "verify", code_for(secret, 1))
    assert error_code(response) == "auth.login_challenge_invalid"
    assert SESSION_COOKIE not in mfa_client.cookies
    assert await rows(owner_engine, org_a.org_id, "SELECT 1 FROM sessions") == []


# --- recovery codes and the lock ---

LOCK_SECONDS_FIRST = 300


async def credential_state(owner_engine: AsyncEngine, org_id: UUID, user_id: UUID) -> Any:
    """The counter, the lock and the spent time step of a user's credential."""
    found = await rows(
        owner_engine,
        org_id,
        "SELECT failed_attempts, locked_until, last_time_step FROM mfa_credentials "
        "WHERE user_id = :user_id",
        user_id=user_id,
    )
    assert len(found) == 1
    return found[0]


async def audit_actions(owner_engine: AsyncEngine, org_id: UUID, *actions: str) -> list[Any]:
    """The audit rows of the given actions, oldest first."""
    return await rows(
        owner_engine,
        org_id,
        "SELECT action, data, data::text AS data_text FROM audit_log "
        "WHERE action = ANY(:actions) ORDER BY id",
        actions=list(actions),
    )


async def wrong_guesses(client: httpx.AsyncClient, secret: str, count: int) -> list[int]:
    """Send `count` wrong codes one after the other and return the status codes."""
    statuses = []
    # One request at a time, so the order of the answers is the order of the guesses.
    for _ in range(count):
        statuses.append((await post_code(client, "verify", wrong_code(secret))).status_code)
    return statuses


async def enrolled_at_code_step(
    client: httpx.AsyncClient, user: SeededUser
) -> tuple[str, list[str]]:
    """Enroll, then sign in again so the client holds a code challenge."""
    secret, codes = await enroll_with_codes(client, user)
    assert (await login(client, user)).json() == {"status": "mfa_code"}
    return secret, codes


async def test_recovery_code_signs_in_once(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A recovery code opens a session once, leaves the time step alone and is audited."""
    _, codes = await enrolled_at_code_step(mfa_client, org_a)
    before = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    response = await post_code(mfa_client, "verify", codes[0])
    assert response.status_code == 200
    assert response.json()["user"]["email"] == OWNER_EMAIL
    assert (await mfa_client.get("/api/roles")).status_code == 200
    after = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert after.last_time_step == before.last_time_step
    used = await audit_actions(owner_engine, org_a.org_id, "auth.recovery_code_used")
    assert [row.data for row in used] == [{"codes_left": 9}]
    logins = await audit_actions(owner_engine, org_a.org_id, "auth.login")
    assert logins[-1].data == {"second_factor": "recovery_code"}
    # The same code at the next sign-in is a wrong code.
    await mfa_client.post("/api/auth/logout")
    await login(mfa_client, org_a)
    again = await post_code(mfa_client, "verify", codes[0])
    assert (again.status_code, error_code(again)) == (401, "auth.mfa_invalid_code")
    assert SESSION_COOKIE not in mfa_client.cookies
    # Another code still works, and the count goes down.
    assert (await post_code(mfa_client, "verify", codes[1])).status_code == 200
    used = await audit_actions(owner_engine, org_a.org_id, "auth.recovery_code_used")
    assert [row.data for row in used] == [{"codes_left": 9}, {"codes_left": 8}]


@pytest.mark.parametrize(
    "spell",
    [
        lambda code: code.lower(),
        lambda code: code.replace("-", " "),
        lambda code: code.replace("-", ""),
        lambda code: f"  {code.lower().replace('-', ' - ')}  ",
    ],
    ids=["lower case", "spaces", "no separators", "padded and mixed"],
)
async def test_recovery_code_spelling(
    spell: Any, mfa_client: httpx.AsyncClient, org_a: SeededUser
) -> None:
    """A recovery code typed in lower case, with spaces or without dashes is accepted."""
    _, codes = await enrolled_at_code_step(mfa_client, org_a)
    response = await post_code(mfa_client, "verify", spell(codes[0]))
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "spell",
    [
        lambda code: f"{code[:3]} {code[3:]}",
        lambda code: f" {code[:3]}-{code[3:]} ",
        lambda code: code.translate(str.maketrans("0123456789", "０１２３４５６７８９")),
    ],
    ids=["space in the middle", "dash and padding", "full-width digits"],
)
async def test_totp_spelling(spell: Any, mfa_client: httpx.AsyncClient, org_a: SeededUser) -> None:
    """A TOTP code typed as apps show it (grouped or full-width) is accepted."""
    secret, _ = await enrolled_at_code_step(mfa_client, org_a)
    response = await post_code(mfa_client, "verify", spell(code_for(secret, 1)))
    assert response.status_code == 200, response.text


async def test_five_wrong_codes_lock(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """The fifth wrong code answers 401 and locks; the next request, even right, gets 429."""
    secret, codes = await enrolled_at_code_step(mfa_client, org_a)
    assert await wrong_guesses(mfa_client, secret, 5) == [401] * 5
    state = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert state.failed_attempts == 5
    assert state.locked_until is not None
    for attempt in (code_for(secret, 1), codes[0]):
        locked = await post_code(mfa_client, "verify", attempt)
        assert (locked.status_code, error_code(locked)) == (429, "auth.mfa_locked")
        assert locked.headers["cache-control"] == "no-store"
        assert 1 <= int(locked.headers["retry-after"]) <= LOCK_SECONDS_FIRST
    assert SESSION_COOKIE not in mfa_client.cookies


async def test_wrong_recovery_codes_count_too(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Wrong TOTP codes and wrong recovery codes share one count."""
    secret, _ = await enrolled_at_code_step(mfa_client, org_a)
    assert await wrong_guesses(mfa_client, secret, 3) == [401] * 3
    for guess in ("ABCD-EFGH-JKLM-NPQR", "abcdefghjklmnpqr"):
        assert (await post_code(mfa_client, "verify", guess)).status_code == 401
    state = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert (state.failed_attempts, state.locked_until is not None) == (5, True)
    locked = await post_code(mfa_client, "verify", code_for(secret, 1))
    assert error_code(locked) == "auth.mfa_locked"


async def test_replayed_totp_code_counts(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A code from a time step already spent is a wrong code, and it counts."""
    secret, _ = await enrolled_at_code_step(mfa_client, org_a)
    assert (await post_code(mfa_client, "verify", code_for(secret, 0))).status_code == 200
    await mfa_client.post("/api/auth/logout")
    await login(mfa_client, org_a)
    replay = await post_code(mfa_client, "verify", code_for(secret, 0))
    assert error_code(replay) == "auth.mfa_invalid_code"
    state = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert state.failed_attempts == 1


async def test_lock_survives_new_challenge_and_restart(
    mfa_client: httpx.AsyncClient,
    second_client: httpx.AsyncClient,
    org_a: SeededUser,
) -> None:
    """A fresh challenge, or a different app instance, does not clear the lock."""
    secret, _ = await enrolled_at_code_step(mfa_client, org_a)
    assert await wrong_guesses(mfa_client, secret, 5) == [401] * 5
    # A new password step makes a new challenge for the same user.
    assert (await login(mfa_client, org_a)).json() == {"status": "mfa_code"}
    again = await post_code(mfa_client, "verify", code_for(secret, 1))
    assert error_code(again) == "auth.mfa_locked"
    # Another process: its own app, its own memory, the same database.
    assert (await login(second_client, org_a)).json() == {"status": "mfa_code"}
    other = await post_code(second_client, "verify", code_for(secret, 1))
    assert (other.status_code, error_code(other)) == (429, "auth.mfa_locked")


@pytest.mark.parametrize(("before", "minutes"), [(9, 10), (14, 20), (19, 40), (24, 60), (29, 60)])
async def test_lock_grows(
    before: int,
    minutes: int,
    mfa_client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
) -> None:
    """Every five more wrong codes double the lock, up to one hour."""
    secret, _ = await enrolled_at_code_step(mfa_client, org_a)
    await rows(
        owner_engine,
        org_a.org_id,
        "UPDATE mfa_credentials SET failed_attempts = :before",
        before=before,
    )
    assert (await post_code(mfa_client, "verify", wrong_code(secret))).status_code == 401
    waited = await rows(
        owner_engine,
        org_a.org_id,
        "SELECT failed_attempts, EXTRACT(EPOCH FROM locked_until - now()) AS seconds "
        "FROM mfa_credentials",
    )
    assert waited[0].failed_attempts == before + 1
    # The lock was set a moment ago, so the remaining time is just under the full length.
    assert minutes * 60 - 30 <= float(waited[0].seconds) <= minutes * 60


async def test_four_wrong_codes_do_not_lock(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Below five there is no lock, and a right code still works and resets the count."""
    secret, _ = await enrolled_at_code_step(mfa_client, org_a)
    assert await wrong_guesses(mfa_client, secret, 4) == [401] * 4
    state = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert (state.failed_attempts, state.locked_until) == (4, None)
    assert (await post_code(mfa_client, "verify", code_for(secret, 1))).status_code == 200
    state = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert (state.failed_attempts, state.locked_until) == (0, None)


@pytest.mark.parametrize("use_recovery_code", [False, True], ids=["totp", "recovery code"])
async def test_after_the_lock_a_right_code_works_and_resets(
    use_recovery_code: bool,
    mfa_client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
) -> None:
    """Once the lock has passed, a right code opens a session and clears count and lock."""
    secret, codes = await enrolled_at_code_step(mfa_client, org_a)
    assert await wrong_guesses(mfa_client, secret, 5) == [401] * 5
    # The lock runs on the database clock, so move it there instead of waiting.
    await rows(
        owner_engine,
        org_a.org_id,
        "UPDATE mfa_credentials SET locked_until = now() - interval '1 second'",
    )
    before = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    attempt = codes[0] if use_recovery_code else code_for(secret, 1)
    assert (await post_code(mfa_client, "verify", attempt)).status_code == 200
    state = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert (state.failed_attempts, state.locked_until) == (0, None)
    assert (state.last_time_step == before.last_time_step) is use_recovery_code


async def test_attempts_while_locked_do_not_count(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """While locked nothing is compared, counted, consumed or audited, and the challenge stays."""
    secret, codes = await enrolled_at_code_step(mfa_client, org_a)
    assert await wrong_guesses(mfa_client, secret, 5) == [401] * 5
    before = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    audit_before = await audit_actions(
        owner_engine, org_a.org_id, "auth.mfa_failed", "auth.mfa_locked", "auth.recovery_code_used"
    )
    for attempt in (wrong_code(secret), code_for(secret, 1), codes[0], codes[0]):
        assert (await post_code(mfa_client, "verify", attempt)).status_code == 429
    after = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert tuple(after) == tuple(before)
    audit_after = await audit_actions(
        owner_engine, org_a.org_id, "auth.mfa_failed", "auth.mfa_locked", "auth.recovery_code_used"
    )
    assert audit_after == audit_before
    assert len(await rows(owner_engine, org_a.org_id, "SELECT 1 FROM login_challenges")) == 1
    unused = await rows(
        owner_engine, org_a.org_id, "SELECT 1 FROM mfa_recovery_codes WHERE used_at IS NULL"
    )
    assert len(unused) == 10


async def test_locked_answer_comes_after_the_challenge_check(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A gone challenge is a timed out sign-in even for a locked user, and is never counted."""
    secret, _ = await enrolled_at_code_step(mfa_client, org_a)
    await rows(
        owner_engine,
        org_a.org_id,
        "UPDATE login_challenges SET expires_at = now() - interval '1 second'",
    )
    gone = await post_code(mfa_client, "verify", wrong_code(secret))
    assert error_code(gone) == "auth.login_challenge_invalid"
    state = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert state.failed_attempts == 0


async def test_retry_after_is_rounded_up_from_the_database_clock(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Retry-After is the whole seconds left on the stored lock, rounded up."""
    secret, _ = await enrolled_at_code_step(mfa_client, org_a)
    await rows(
        owner_engine,
        org_a.org_id,
        "UPDATE mfa_credentials SET failed_attempts = 5, "
        "locked_until = clock_timestamp() + interval '59.999 seconds'",
    )
    locked = await post_code(mfa_client, "verify", code_for(secret, 1))
    assert locked.status_code == 429
    retry_after = locked.headers["retry-after"]
    # A whole number of seconds, taken from the stored lock: the lock ends 59.999 s from
    # now, so the answer is 60 minus however long the machine stalled. The range tolerates
    # a stall of almost a minute, yet excludes the 300 s of a lock made from the failure count.
    assert retry_after.isdigit()
    assert 1 <= int(retry_after) <= 60


async def test_concurrent_wrong_codes_all_count(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Ten simultaneous wrong codes give five 401 and five 429: no guess slips past the lock."""
    secret, _ = await enrolled_at_code_step(mfa_client, org_a)
    answers = await asyncio.gather(
        *[post_code(mfa_client, "verify", wrong_code(secret)) for _ in range(10)]
    )
    statuses = sorted(answer.status_code for answer in answers)
    assert statuses == [401] * 5 + [429] * 5
    state = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert state.failed_attempts == 5


async def test_one_recovery_code_is_spent_once_by_simultaneous_requests(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Two requests with the same recovery code open one session and spend one code."""
    _, codes = await enrolled_at_code_step(mfa_client, org_a)
    answers = await asyncio.gather(*[post_code(mfa_client, "verify", codes[0]) for _ in range(4)])
    statuses = sorted(answer.status_code for answer in answers)
    assert statuses == [200, 401, 401, 401]
    assert len(await rows(owner_engine, org_a.org_id, "SELECT 1 FROM sessions")) == 1
    spent = await rows(
        owner_engine, org_a.org_id, "SELECT 1 FROM mfa_recovery_codes WHERE used_at IS NOT NULL"
    )
    assert len(spent) == 1
    used = await audit_actions(owner_engine, org_a.org_id, "auth.recovery_code_used")
    assert len(used) == 1
    state = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert state.failed_attempts == 0


async def test_recovery_code_of_another_user_does_not_work(
    mfa_client: httpx.AsyncClient,
    second_client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    hr_admin_a: SeededUser,
) -> None:
    """Row level security only separates organizations; the user check is the code's own."""
    _, codes_a = await enrolled_at_code_step(mfa_client, org_a)
    await enrolled_at_code_step(second_client, hr_admin_a)
    stolen = await post_code(second_client, "verify", codes_a[0])
    assert (stolen.status_code, error_code(stolen)) == (401, "auth.mfa_invalid_code")
    assert SESSION_COOKIE not in second_client.cookies
    # It is still unspent for its owner, and the other user's wrong guess was counted.
    spent = await rows(
        owner_engine, org_a.org_id, "SELECT 1 FROM mfa_recovery_codes WHERE used_at IS NOT NULL"
    )
    assert spent == []
    other = await credential_state(owner_engine, org_a.org_id, hr_admin_a.user_id)
    assert other.failed_attempts == 1
    assert (await post_code(mfa_client, "verify", codes_a[0])).status_code == 200


async def test_codes_left_counts_only_the_signed_in_users_codes(
    mfa_client: httpx.AsyncClient,
    second_client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    hr_admin_a: SeededUser,
) -> None:
    """With two enrolled users in one org, each audit row counts only its own user's codes."""
    _, codes_a = await enrolled_at_code_step(mfa_client, org_a)
    _, codes_hr = await enrolled_at_code_step(second_client, hr_admin_a)
    assert (await post_code(mfa_client, "verify", codes_a[0])).status_code == 200
    assert (await post_code(second_client, "verify", codes_hr[0])).status_code == 200
    used = await audit_actions(owner_engine, org_a.org_id, "auth.recovery_code_used")
    assert [row.data for row in used] == [{"codes_left": 9}, {"codes_left": 9}]


async def test_failures_are_audited(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Five wrong codes leave five failed rows and one locked row, and no typed code."""
    secret, _ = await enrolled_at_code_step(mfa_client, org_a)
    typed = [wrong_code(secret)] * 4 + ["ABCD-EFGH-JKLM-NPQR"]
    for guess in typed:
        assert (await post_code(mfa_client, "verify", guess)).status_code == 401
    failed = await audit_actions(owner_engine, org_a.org_id, "auth.mfa_failed")
    locked = await audit_actions(owner_engine, org_a.org_id, "auth.mfa_locked")
    assert (len(failed), len(locked)) == (5, 1)
    for row in [*failed, *locked]:
        for guess in typed:
            assert guess not in row.data_text
            assert guess.replace("-", "") not in row.data_text


async def test_changed_encryption_key(
    mfa_client: httpx.AsyncClient,
    mfa_settings: Settings,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
) -> None:
    """An app with another key answers 500 without a secret, lets nobody in and counts nothing."""
    secret, codes = await enrolled_at_code_step(mfa_client, org_a)
    token = challenge_token(mfa_client)
    other_key = new_encryption_key()
    other_settings = mfa_settings.model_copy(update={"mfa_encryption_keys": SecretStr(other_key)})
    async with client_with(other_settings) as other:
        other.cookies.set(LOGIN_CHALLENGE_COOKIE, token, path="/api/auth")
        with structlog.testing.capture_logs() as events:
            responses = [
                await post_code(other, "verify", code_for(secret, 1)),
                await post_code(other, "verify", codes[0]),
                await post_code(other, "verify", wrong_code(secret)),
            ]
        for response in responses:
            assert (response.status_code, error_code(response)) == (
                500,
                "auth.mfa_secret_unreadable",
            )
            assert SESSION_COOKIE not in other.cookies
            for secret_value in (secret, other_key, token, *codes):
                assert secret_value not in response.text
        logged = str(events)
        for secret_value in (secret, other_key, token, *codes):
            assert secret_value not in logged
        assert any(event.get("code") == "auth.mfa_secret_unreadable" for event in events)
    state = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert (state.failed_attempts, state.locked_until) == (0, None)
    assert await rows(owner_engine, org_a.org_id, "SELECT 1 FROM sessions") == []
    unused = await rows(
        owner_engine, org_a.org_id, "SELECT 1 FROM mfa_recovery_codes WHERE used_at IS NULL"
    )
    assert len(unused) == 10
