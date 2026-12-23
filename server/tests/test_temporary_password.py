"""Temporary passwords: they open no session and only lead to choosing an own password."""

import asyncio
import re
import threading
from collections.abc import AsyncIterator
from functools import cache
from typing import Any

import httpx
import pytest
import pytest_asyncio
import structlog.testing
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.config import Settings
from openflow.core.db import session_factory_for, set_org_context
from openflow.core.mfa_secrets import SecretCipher, new_totp_secret
from openflow.core.rate_limit import LoginRateLimiter
from openflow.core.security import LOGIN_CHALLENGE_COOKIE, SESSION_COOKIE, hash_password
from openflow.core.temporary_password import (
    TEMPORARY_PASSWORD_DAYS,
    WORDS,
    new_temporary_password,
)
from openflow.repositories import sessions as sessions_repository
from openflow.repositories import users as users_repository
from openflow.services import auth as auth_service
from openflow.services import new_password as new_password_service
from tests.concurrency_helpers import FAILSAFE_SECONDS, done_or_blocked, pause_after
from tests.conftest import TEST_PASSWORD, SeededUser, client_with, seed_user_with_role
from tests.mfa_helpers import audit_actions, code_for, error_code, login, post_code, rows

TEMPORARY = "mango-river-42"
CHOSEN = "my own passphrase"


@cache
def cached_hash(password: str) -> str:
    """Hash a test password once per run (argon2 is slow by design)."""
    return hash_password(password)


async def set_password(
    owner_engine: AsyncEngine, user: SeededUser, password: str, *, valid_days: int | None
) -> None:
    """Give the user a password as an admin would, temporary when valid_days is set."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, user.org_id)
        await users_repository.set_password(
            session, user.user_id, cached_hash(password), valid_days=valid_days
        )


async def make_temporary(owner_engine: AsyncEngine, user: SeededUser) -> SeededUser:
    """Replace the user's password by the temporary one and return the matching credentials."""
    await set_password(owner_engine, user, TEMPORARY, valid_days=TEMPORARY_PASSWORD_DAYS)
    return SeededUser(user.org_id, user.user_id, user.username, TEMPORARY)


async def expire_password(owner_engine: AsyncEngine, user: SeededUser) -> None:
    """Move the temporary password's expiry into the past, by the database clock."""
    await rows(
        owner_engine,
        user.org_id,
        "UPDATE users SET password_expires_at = now() - interval '1 second' WHERE id = :user_id",
        user_id=user.user_id,
    )


async def choose(client: httpx.AsyncClient, password: str = CHOSEN) -> httpx.Response:
    """POST the chosen password to /api/auth/new-password."""
    return await client.post("/api/auth/new-password", json={"new_password": password})


async def table_count(owner_engine: AsyncEngine, user: SeededUser, table: str) -> int:
    """How many rows of the table belong to the user (the table name is a test constant)."""
    found = await rows(
        owner_engine,
        user.org_id,
        f"SELECT count(*) AS total FROM {table} WHERE user_id = :user_id",
        user_id=user.user_id,
    )
    return found[0].total


async def add_authenticator(owner_engine: AsyncEngine, settings: Settings, user: SeededUser) -> str:
    """Store an authenticator for the user and return its secret."""
    secret = new_totp_secret()
    cipher = SecretCipher(settings.mfa_encryption_keys.get_secret_value())
    await rows(
        owner_engine,
        user.org_id,
        "INSERT INTO mfa_credentials (org_id, user_id, secret, last_time_step) "
        "VALUES (:org_id, :user_id, :secret, 0)",
        org_id=user.org_id,
        user_id=user.user_id,
        secret=cipher.encrypt(user.user_id, secret),
    )
    return secret


@pytest_asyncio.fixture
async def temporary_a(owner_engine: AsyncEngine, evaluator_a: SeededUser) -> SeededUser:
    """A user of org A whose password is temporary."""
    return await make_temporary(owner_engine, evaluator_a)


@pytest_asyncio.fixture
async def mfa_client(
    mfa_settings: Settings, frozen_clock: None
) -> AsyncIterator[httpx.AsyncClient]:
    """A client on an app that requires MFA for privileged users."""
    async with client_with(mfa_settings) as http_client:
        yield http_client


def test_word_list_is_the_eff_short_list_without_the_hyphenated_word() -> None:
    """1,295 different words of letters only, so a password has exactly two hyphens."""
    assert len(WORDS) == 1295
    assert len(set(WORDS)) == 1295
    assert all(re.fullmatch(r"[a-z]+", word) for word in WORDS)
    assert len(WORDS) ** 2 * 90 >= 100_000_000


def test_generated_passwords_use_the_whole_list() -> None:
    """Two words and a two-digit number, not all from a few words."""
    used: set[str] = set()
    for password in (new_temporary_password() for _ in range(1000)):
        assert re.fullmatch(r"[a-z]+-[a-z]+-[1-9][0-9]", password), password
        first, second, _ = password.split("-")
        used |= {first, second}
    assert used <= set(WORDS)
    assert len(used) > 500
    assert TEMPORARY_PASSWORD_DAYS == 7


async def test_temporary_password_is_valid_for_seven_days(
    owner_engine: AsyncEngine, temporary_a: SeededUser
) -> None:
    """set_password stamps the expiry from the database clock."""
    found = await rows(
        owner_engine,
        temporary_a.org_id,
        "SELECT password_expires_at - now() AS remaining FROM users WHERE id = :user_id",
        user_id=temporary_a.user_id,
    )
    assert 6.99 < found[0].remaining.total_seconds() / 86400 <= 7


async def test_temporary_password_opens_no_session(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, temporary_a: SeededUser
) -> None:
    """The right temporary password gives a 15 minute challenge and nothing else."""
    response = await login(client, temporary_a)
    assert response.status_code == 200
    assert response.json() == {"status": "new_password"}
    assert SESSION_COOKIE not in client.cookies
    assert LOGIN_CHALLENGE_COOKIE in client.cookies
    assert "max-age=900" in response.headers["set-cookie"].lower()
    assert (await client.get("/api/auth/me")).status_code == 401
    challenges = await rows(
        owner_engine,
        temporary_a.org_id,
        "SELECT purpose, expires_at - created_at AS span FROM login_challenges",
    )
    assert [(row.purpose, row.span.total_seconds()) for row in challenges] == [("password", 900)]
    assert await table_count(owner_engine, temporary_a, "sessions") == 0


async def test_choosing_a_password_signs_in(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, temporary_a: SeededUser
) -> None:
    """The chosen password signs in from then on; the temporary one no longer does."""
    with structlog.testing.capture_logs() as events:
        await login(client, temporary_a)
        response = await choose(client)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "signed_in"
    assert response.json()["me"]["user"]["username"] == temporary_a.username
    assert SESSION_COOKIE in client.cookies
    assert LOGIN_CHALLENGE_COOKIE not in client.cookies
    assert (await client.get("/api/auth/me")).status_code == 200
    assert await table_count(owner_engine, temporary_a, "login_challenges") == 0
    assert (await client.post("/api/auth/logout")).status_code == 204

    old = await login(client, temporary_a)
    assert (old.status_code, error_code(old)) == (401, "auth.invalid_credentials")
    new = await client.post(
        "/api/auth/login", json={"username": temporary_a.username, "password": CHOSEN}
    )
    assert new.json()["status"] == "signed_in"

    changes = await audit_actions(owner_engine, temporary_a.org_id, "auth.password_changed")
    assert len(changes) == 1
    # Neither password reaches the audit trail or the log.
    audited = await rows(
        owner_engine, temporary_a.org_id, "SELECT data::text AS data FROM audit_log"
    )
    lines = [row.data or "" for row in audited] + [str(event) for event in events]
    for needle in (TEMPORARY, CHOSEN):
        assert not any(needle in line for line in lines)


async def test_choosing_ends_the_users_other_sessions(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    temporary_a: SeededUser,
) -> None:
    """Sessions from before are deleted; other users keep theirs."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_a.org_id)
        for user, token_hash in ((temporary_a, b"old" * 11), (org_a, b"own" * 11)):
            await sessions_repository.insert_session(
                session,
                org_id=user.org_id,
                user_id=user.user_id,
                token_hash=token_hash,
                ttl_hours=1,
                mfa_verified=False,
            )
    await login(client, temporary_a)
    assert (await choose(client)).status_code == 200
    assert await table_count(owner_engine, temporary_a, "sessions") == 1
    assert await table_count(owner_engine, org_a, "sessions") == 1
    stale = await rows(
        owner_engine,
        org_a.org_id,
        "SELECT 1 FROM sessions WHERE token_hash = :token_hash",
        token_hash=b"old" * 11,
    )
    assert stale == []


async def test_choosing_leads_to_mfa_setup(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A role that needs MFA sets it up after choosing, and only then gets a session."""
    recruiter = await seed_user_with_role(
        owner_engine, org_id=org_a.org_id, username="rec@x.test", role_key="recruiter"
    )
    recruiter = await make_temporary(owner_engine, recruiter)
    assert (await login(mfa_client, recruiter)).json() == {"status": "new_password"}
    response = await choose(mfa_client)
    assert response.json()["status"] == "mfa_setup", response.text
    assert SESSION_COOKIE not in mfa_client.cookies
    confirmed = await post_code(mfa_client, "setup", code_for(response.json()["secret"]))
    assert confirmed.status_code == 200, confirmed.text


async def test_choosing_still_asks_for_a_code(
    mfa_client: httpx.AsyncClient,
    mfa_settings: Settings,
    owner_engine: AsyncEngine,
    temporary_a: SeededUser,
) -> None:
    """An account with an authenticator is asked for a code after choosing."""
    secret = await add_authenticator(owner_engine, mfa_settings, temporary_a)
    assert (await login(mfa_client, temporary_a)).json() == {"status": "new_password"}
    response = await choose(mfa_client)
    assert response.json() == {"status": "mfa_code"}
    assert SESSION_COOKIE not in mfa_client.cookies
    assert (await post_code(mfa_client, "verify", code_for(secret))).status_code == 200


async def test_closing_the_page_changes_nothing(
    client: httpx.AsyncClient, temporary_a: SeededUser
) -> None:
    """Until a password is chosen the temporary one keeps working."""
    assert (await login(client, temporary_a)).json() == {"status": "new_password"}
    client.cookies.clear()
    assert (await login(client, temporary_a)).json() == {"status": "new_password"}
    assert (await choose(client)).status_code == 200


async def test_expired_temporary_password_fails_like_a_wrong_one(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, temporary_a: SeededUser
) -> None:
    """The same answer as a wrong password, and it counts towards the sign-in limit."""
    wrong = await client.post(
        "/api/auth/login", json={"username": temporary_a.username, "password": "wrong password"}
    )
    await expire_password(owner_engine, temporary_a)
    same = ("code", "message", "details")
    # The wrong try above and these four fill the limit of five.
    for _ in range(4):
        expired = await login(client, temporary_a)
        assert expired.status_code == wrong.status_code == 401
        assert [expired.json()["error"][key] for key in same] == [
            wrong.json()["error"][key] for key in same
        ]
        assert LOGIN_CHALLENGE_COOKIE not in client.cookies
    assert error_code(await login(client, temporary_a)) == "auth.too_many_attempts"


async def test_temporary_password_expiring_between_the_steps(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, temporary_a: SeededUser
) -> None:
    """A challenge does not outlive the temporary password that gave it."""
    await login(client, temporary_a)
    await expire_password(owner_engine, temporary_a)
    query = "SELECT password_hash, password_expires_at FROM users ORDER BY id"
    before = await rows(owner_engine, temporary_a.org_id, query)
    response = await choose(client)
    assert (response.status_code, error_code(response)) == (401, "auth.invalid_credentials")
    assert SESSION_COOKIE not in client.cookies
    assert await rows(owner_engine, temporary_a.org_id, query) == before
    assert await table_count(owner_engine, temporary_a, "sessions") == 0


async def test_refused_choice_keeps_the_challenge(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, temporary_a: SeededUser
) -> None:
    """Too short and unchanged passwords change nothing; a good one still works after both."""
    await login(client, temporary_a)
    short = await choose(client, "seven77")
    assert (short.status_code, error_code(short)) == (422, "request.validation_error")
    assert "seven77" not in short.text
    unchanged = await choose(client, TEMPORARY)
    assert (unchanged.status_code, error_code(unchanged)) == (422, "user.password_unchanged")
    assert TEMPORARY not in unchanged.text
    assert await table_count(owner_engine, temporary_a, "login_challenges") == 1
    assert (await choose(client, "eight888")).status_code == 200


@pytest.mark.parametrize("purpose", ["code", "setup"])
async def test_other_challenges_are_refused_at_new_password(
    purpose: str,
    mfa_client: httpx.AsyncClient,
    mfa_settings: Settings,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
) -> None:
    """Only a password challenge changes a password, even while the password is temporary."""
    if purpose == "code":
        await add_authenticator(owner_engine, mfa_settings, org_a)
    assert (await login(mfa_client, org_a)).json()["status"] == f"mfa_{purpose}"
    # Temporary from here on, so only the purpose stands between the challenge and a change.
    await make_temporary(owner_engine, org_a)
    response = await choose(mfa_client)
    assert (response.status_code, error_code(response)) == (401, "auth.login_challenge_invalid")


async def test_password_challenge_is_refused_by_the_mfa_routes(
    mfa_client: httpx.AsyncClient,
    mfa_settings: Settings,
    owner_engine: AsyncEngine,
    temporary_a: SeededUser,
) -> None:
    """A password challenge is no second factor step."""
    secret = await add_authenticator(owner_engine, mfa_settings, temporary_a)
    await login(mfa_client, temporary_a)
    for route in ("verify", "setup"):
        response = await post_code(mfa_client, route, code_for(secret))
        assert error_code(response) == "auth.login_challenge_invalid", route
    assert await table_count(owner_engine, temporary_a, "sessions") == 0


async def test_challenge_is_refused_once_the_password_is_not_temporary(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, temporary_a: SeededUser
) -> None:
    """A leftover challenge cannot overwrite an ordinary password."""
    await login(client, temporary_a)
    await set_password(owner_engine, temporary_a, TEST_PASSWORD, valid_days=None)
    response = await choose(client)
    assert (response.status_code, error_code(response)) == (401, "auth.login_challenge_invalid")


async def test_choosing_without_a_challenge(client: httpx.AsyncClient) -> None:
    """No cookie, no change; the answer is not cached."""
    response = await choose(client)
    assert (response.status_code, error_code(response)) == (401, "auth.login_challenge_invalid")
    assert response.headers["cache-control"] == "no-store"


async def test_answers_of_new_password_are_not_cached(
    mfa_client: httpx.AsyncClient, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """This route can answer with a setup secret, so nothing of it is stored."""
    await login(mfa_client, await make_temporary(owner_engine, org_a))
    for password in ("seven77", TEMPORARY, CHOSEN):
        response = await choose(mfa_client, password)
        assert response.headers.get("cache-control") == "no-store", response.text
    assert response.json()["status"] == "mfa_setup"


async def test_two_simultaneous_choices_change_the_password_once(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, temporary_a: SeededUser
) -> None:
    """A double click changes it once; the loser gets a timed out challenge."""
    await login(client, temporary_a)
    first, second = await asyncio.gather(choose(client), choose(client))
    assert sorted([first.status_code, second.status_code]) == [200, 401]
    loser = first if first.status_code == 401 else second
    assert error_code(loser) == "auth.login_challenge_invalid"
    changes = await audit_actions(owner_engine, temporary_a.org_id, "auth.password_changed")
    assert len(changes) == 1
    assert await table_count(owner_engine, temporary_a, "sessions") == 1


@pytest.mark.parametrize("temporary", [False, True], ids=["ordinary", "temporary"])
@pytest.mark.parametrize("change", ["password", "deactivation"])
async def test_password_changed_during_sign_in(
    change: str,
    temporary: bool,
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    evaluator_a: SeededUser,
) -> None:
    """A change after the hash check and before the session leaves nothing behind."""
    user = await make_temporary(owner_engine, evaluator_a) if temporary else evaluator_a
    checked, resume = threading.Event(), threading.Event()
    real_verify = auth_service.verify_or_dummy

    def paused_verify(password_hash: str | None, password: str) -> bool:
        """Check for real, then wait in the worker thread until the change is committed."""
        result = real_verify(password_hash, password)
        checked.set()
        assert resume.wait(FAILSAFE_SECONDS)
        return result

    monkeypatch.setattr(auth_service, "verify_or_dummy", paused_verify)
    signing_in = asyncio.create_task(login(client, user))
    assert await asyncio.to_thread(checked.wait, FAILSAFE_SECONDS)
    if change == "password":
        await set_password(owner_engine, user, "another password", valid_days=None)
    else:
        await rows(
            owner_engine,
            user.org_id,
            "UPDATE users SET is_active = false WHERE id = :user_id",
            user_id=user.user_id,
        )
    resume.set()
    response = await signing_in
    assert (response.status_code, error_code(response)) == (401, "auth.invalid_credentials")
    assert await table_count(owner_engine, user, "sessions") == 0
    assert await table_count(owner_engine, user, "login_challenges") == 0


async def test_password_change_waits_for_a_sign_in_and_ends_its_session(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    evaluator_a: SeededUser,
) -> None:
    """A change cannot slip in between the re-read and the new session."""
    locked, resume = pause_after(monkeypatch, users_repository, "lock_login")

    async def change_and_sign_out() -> None:
        """What an admin's new temporary password does: change, then delete the sessions."""
        async with session_factory_for(owner_engine)() as session, session.begin():
            await set_org_context(session, evaluator_a.org_id)
            await users_repository.set_password(
                session, evaluator_a.user_id, cached_hash(TEMPORARY), valid_days=7
            )
            await sessions_repository.delete_sessions_of_user(session, evaluator_a.user_id)

    signing_in = asyncio.create_task(login(client, evaluator_a))
    await asyncio.wait_for(locked.wait(), FAILSAFE_SECONDS)
    changing = asyncio.create_task(change_and_sign_out())
    state = await done_or_blocked(owner_engine, evaluator_a.org_id, changing)
    resume.set()
    await changing
    assert (await signing_in).status_code == 200
    assert state == "blocked"
    assert await table_count(owner_engine, evaluator_a, "sessions") == 0


async def reset_by_the_owner(
    settings: Settings, owner: SeededUser, user: SeededUser
) -> httpx.Response:
    """Sign the owner in and give the user a new temporary password."""
    async with client_with(settings) as admin:
        assert (await login(admin, owner)).json()["status"] == "signed_in"
        return await admin.post(
            f"/api/users/{user.user_id}/temporary-password", json={"password": owner.password}
        )


async def assert_only_the_admins_password_works(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, user: SeededUser, reset: httpx.Response
) -> None:
    """Nothing from before is left, and only the new temporary password signs in."""
    assert reset.status_code == 200, reset.text
    assert await table_count(owner_engine, user, "sessions") == 0
    assert await table_count(owner_engine, user, "login_challenges") == 0
    client.cookies.clear()
    for password in (CHOSEN, user.password):
        refused = await client.post(
            "/api/auth/login", json={"username": user.username, "password": password}
        )
        assert error_code(refused) == "auth.invalid_credentials"
    accepted = await client.post(
        "/api/auth/login",
        json={"username": user.username, "password": reset.json()["temporary_password"]},
    )
    assert accepted.json() == {"status": "new_password"}


async def test_new_temporary_password_waits_for_a_choice_and_replaces_it(
    client: httpx.AsyncClient,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    temporary_a: SeededUser,
) -> None:
    """The choice holds the user's row first: the admin's change comes after it and wins."""
    await login(client, temporary_a)
    locked, resume = pause_after(monkeypatch, users_repository, "lock_user")
    choosing = asyncio.create_task(choose(client))
    await asyncio.wait_for(locked.wait(), FAILSAFE_SECONDS)
    replacing = asyncio.create_task(reset_by_the_owner(test_settings, org_a, temporary_a))
    state = await done_or_blocked(owner_engine, temporary_a.org_id, replacing)
    resume.set()
    response = await choosing
    reset = await replacing
    assert state == "blocked"
    assert response.status_code == 200, response.text
    await assert_only_the_admins_password_works(client, owner_engine, temporary_a, reset)


async def test_choice_waits_for_a_new_temporary_password_and_is_refused(
    client: httpx.AsyncClient,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    temporary_a: SeededUser,
) -> None:
    """The admin holds the user's row first: the waiting choice changes nothing."""
    await login(client, temporary_a)
    # After the new password is written, before the sign-in in progress is deleted.
    written, resume = pause_after(monkeypatch, users_repository, "set_password")
    replacing = asyncio.create_task(reset_by_the_owner(test_settings, org_a, temporary_a))
    await asyncio.wait_for(written.wait(), FAILSAFE_SECONDS)
    choosing = asyncio.create_task(choose(client))
    state = await done_or_blocked(owner_engine, temporary_a.org_id, choosing)
    resume.set()
    reset = await replacing
    response = await choosing
    assert state == "blocked"
    assert (response.status_code, error_code(response)) == (401, "auth.login_challenge_invalid")
    changes = await audit_actions(owner_engine, temporary_a.org_id, "auth.password_changed")
    assert changes == []
    await assert_only_the_admins_password_works(client, owner_engine, temporary_a, reset)


@pytest.mark.parametrize("moment", ["between_the_steps", "during_the_choice"])
async def test_deactivated_user_cannot_choose_a_password(
    moment: str,
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    temporary_a: SeededUser,
) -> None:
    """Deactivation after the sign-in leaves the password as it was and opens nothing."""
    await login(client, temporary_a)
    query = "SELECT password_hash, password_expires_at FROM users ORDER BY id"
    before = await rows(owner_engine, temporary_a.org_id, query)

    async def deactivate() -> None:
        """Turn the user off and commit."""
        await rows(
            owner_engine,
            temporary_a.org_id,
            "UPDATE users SET is_active = false WHERE id = :user_id",
            user_id=temporary_a.user_id,
        )

    if moment == "between_the_steps":
        await deactivate()
    else:
        # After the route has resolved the challenge, before it locks the user.
        real_lock = users_repository.lock_user

        async def deactivate_then_lock(*args: Any) -> Any:
            """Commit the deactivation, then run the real query."""
            await deactivate()
            return await real_lock(*args)

        monkeypatch.setattr(users_repository, "lock_user", deactivate_then_lock)
    response = await choose(client)
    assert (response.status_code, error_code(response)) == (401, "auth.login_challenge_invalid")
    assert SESSION_COOKIE not in client.cookies
    assert await table_count(owner_engine, temporary_a, "sessions") == 0
    assert await rows(owner_engine, temporary_a.org_id, query) == before


async def spend_attempts(client: httpx.AsyncClient, count: int = 5) -> None:
    """Send the unchanged temporary password, which is refused after it counted as a try."""
    for _ in range(count):
        response = await choose(client, TEMPORARY)
        assert error_code(response) == "user.password_unchanged", response.text


def assert_limited(response: httpx.Response) -> None:
    """The answer of a reached limit, with the time to wait."""
    assert (response.status_code, error_code(response)) == (429, "auth.too_many_attempts")
    assert int(response.headers["Retry-After"]) > 0


async def test_a_blocked_choice_waits_for_no_lock_and_hashes_nothing(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    temporary_a: SeededUser,
) -> None:
    """The sixth try is refused before the user's row is locked or Argon2 runs."""
    await login(client, temporary_a)
    await spend_attempts(client)
    costly: list[str] = []
    for name in ("verify_password", "hash_password"):
        monkeypatch.setattr(
            new_password_service, name, lambda *args, name=name: costly.append(name)
        )
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, temporary_a.org_id)
        await users_repository.lock_user(session, temporary_a.user_id)
        choosing = asyncio.create_task(choose(client))
        state = await done_or_blocked(owner_engine, temporary_a.org_id, choosing)
    assert_limited(await choosing)
    assert state == "done"
    assert costly == []


async def test_parallel_choices_cannot_pass_the_limit(
    client: httpx.AsyncClient, temporary_a: SeededUser
) -> None:
    """Of eight at once, five are tried."""
    await login(client, temporary_a)
    answers = await asyncio.gather(*(choose(client, TEMPORARY) for _ in range(8)))
    assert sorted(answer.status_code for answer in answers) == [422] * 5 + [429] * 3


async def test_a_blocked_choice_works_again_after_the_window(
    test_settings: Settings, temporary_a: SeededUser
) -> None:
    """A refusal by the limit leaves the challenge and the temporary password usable."""
    now = [1000.0]
    async with client_with(test_settings, LoginRateLimiter(clock=lambda: now[0])) as client:
        await login(client, temporary_a)
        await spend_attempts(client)
        assert_limited(await choose(client))
        now[0] += 301
        assert (await choose(client)).json()["status"] == "signed_in"


async def test_the_choice_limit_is_apart_from_signing_in(
    client: httpx.AsyncClient, temporary_a: SeededUser
) -> None:
    """Signing in still works while choosing is blocked, and does not unblock it."""
    await login(client, temporary_a)
    await spend_attempts(client)
    assert_limited(await choose(client))
    assert (await login(client, temporary_a)).json() == {"status": "new_password"}
    assert_limited(await choose(client))


async def test_the_choice_limit_is_per_user(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    temporary_a: SeededUser,
) -> None:
    """One user's blocked step does not block another's."""
    await login(client, temporary_a)
    await spend_attempts(client)
    assert_limited(await choose(client))
    other = await make_temporary(owner_engine, org_a)
    client.cookies.clear()
    await login(client, other)
    assert (await choose(client)).status_code == 200


async def test_a_chosen_password_resets_the_limit(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, temporary_a: SeededUser
) -> None:
    """After a success all five tries are there again."""
    await login(client, temporary_a)
    await spend_attempts(client, 4)
    assert (await choose(client)).status_code == 200
    await make_temporary(owner_engine, temporary_a)
    client.cookies.clear()
    await login(client, temporary_a)
    await spend_attempts(client)


async def test_choosing_does_not_block_a_new_session(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    temporary_a: SeededUser,
) -> None:
    """The user's lock lets a session insert through, so a sign-in cannot deadlock with it."""
    await login(client, temporary_a)
    locked, resume = pause_after(monkeypatch, users_repository, "lock_user")
    choosing = asyncio.create_task(choose(client))
    await asyncio.wait_for(locked.wait(), FAILSAFE_SECONDS)
    try:
        async with session_factory_for(owner_engine)() as session, session.begin():
            await set_org_context(session, temporary_a.org_id)
            # Fail instead of waiting when the insert is blocked.
            await session.execute(text("SET LOCAL lock_timeout = '2s'"))
            await sessions_repository.insert_session(
                session,
                org_id=temporary_a.org_id,
                user_id=temporary_a.user_id,
                token_hash=b"new" * 11,
                ttl_hours=1,
                mfa_verified=False,
            )
    finally:
        resume.set()
        response = await choosing
    assert response.status_code == 200, response.text
