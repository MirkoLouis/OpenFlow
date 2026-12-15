"""The account page routes: turn MFA on, replace it, new recovery codes, turn it off."""

import asyncio
from typing import Any

import httpx
import pytest
import structlog.testing
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.authz import load_principal
from openflow.core.config import Settings
from openflow.core.db import session_factory_for, set_org_context
from openflow.core.errors import AppError
from openflow.core.mfa_secrets import SecretCipher, hash_recovery_code
from openflow.core.rate_limit import LoginRateLimiter
from openflow.core.security import SESSION_COOKIE
from openflow.services import mfa_account
from openflow.services.mfa_account import PasswordCheck
from tests.conftest import TEST_PASSWORD, SeededUser, client_with
from tests.mfa_helpers import (
    audit_actions,
    code_for,
    credential_state,
    error_code,
    login,
    post_code,
    rows,
    sign_in_with_mfa,
    user_rows,
    wrong_code,
)

BASE = "/api/auth/mfa"
WRONG_PASSWORD = "not the password"
CHANGES = ["enable", "replace", "recovery-codes", "disable"]


async def post(client: httpx.AsyncClient, route: str, **body: Any) -> httpx.Response:
    """POST a JSON body to an account route."""
    return await client.post(f"{BASE}/{route}", json=body)


async def start(client: httpx.AsyncClient, code: str | None = None) -> httpx.Response:
    """Start a setup with the right password, and a code when the account has one to give."""
    return await post(client, "enrollment", password=TEST_PASSWORD, code=code)


async def confirm(client: httpx.AsyncClient, code: str) -> httpx.Response:
    """Confirm the started setup."""
    return await post(client, "enrollment/confirm", code=code)


async def turn_on(client: httpx.AsyncClient) -> tuple[str, list[str]]:
    """Turn MFA on for a signed-in user without it; return the secret and recovery codes."""
    started = await start(client)
    assert started.status_code == 200, started.text
    secret = started.json()["secret"]
    confirmed = await confirm(client, code_for(secret, -1))
    assert confirmed.status_code == 200, confirmed.text
    return secret, confirmed.json()["recovery_codes"]


async def fresh_code(owner_engine: AsyncEngine, user: SeededUser, secret: str) -> str:
    """A code the account accepts now: forget which time step was spent last."""
    await rows(
        owner_engine,
        user.org_id,
        "UPDATE mfa_credentials SET last_time_step = 0 WHERE user_id = :user_id",
        user_id=user.user_id,
    )
    return code_for(secret)


async def change_mfa(
    change: str, client: httpx.AsyncClient, owner_engine: AsyncEngine, user: SeededUser, secret: str
) -> httpx.Response:
    """Carry out one change on an account that has MFA (or not yet, for enable)."""
    if change == "enable":
        return await confirm(client, code_for((await start(client)).json()["secret"]))
    code = await fresh_code(owner_engine, user, secret)
    if change == "replace":
        started = await start(client, code)
        assert started.status_code == 200, started.text
        return await confirm(client, code_for(started.json()["secret"]))
    return await post(client, change, password=TEST_PASSWORD, code=code)


async def stored_secret(owner_engine: AsyncEngine, user: SeededUser) -> bytes:
    """The encrypted secret of the user's authenticator."""
    found = await rows(
        owner_engine,
        user.org_id,
        "SELECT secret FROM mfa_credentials WHERE user_id = :user_id",
        user_id=user.user_id,
    )
    return found[0].secret


async def unused_code_hashes(owner_engine: AsyncEngine, user: SeededUser) -> set[bytes]:
    """The hashes of the user's recovery codes that still work."""
    found = await rows(
        owner_engine,
        user.org_id,
        "SELECT code_hash FROM mfa_recovery_codes WHERE user_id = :user_id AND used_at IS NULL",
        user_id=user.user_id,
    )
    return {row.code_hash for row in found}


async def test_status(clients: Any, org_a: SeededUser, evaluator_a: SeededUser) -> None:
    """The page learns whether MFA is on, whether it must be, and how many codes are left."""
    optional = await clients()
    await login(optional, evaluator_a)
    expected = {"enabled": False, "required": False, "recovery_codes_left": 0}
    assert (await optional.get(BASE)).json() == expected
    required = await clients()
    _, codes = await sign_in_with_mfa(required, org_a)
    expected = {"enabled": True, "required": True, "recovery_codes_left": 10}
    assert (await required.get(BASE)).json() == expected
    # Signing in with a recovery code uses one up.
    other = await clients()
    await login(other, org_a)
    assert (await post_code(other, "verify", codes[0])).status_code == 200
    assert (await other.get(BASE)).json()["recovery_codes_left"] == 9


@pytest.mark.parametrize(
    ("method", "route"),
    [
        ("GET", ""),
        ("POST", "/enrollment"),
        ("POST", "/enrollment/confirm"),
        ("POST", "/recovery-codes"),
        ("POST", "/disable"),
    ],
)
async def test_nobody_signed_in(clients: Any, method: str, route: str) -> None:
    """Every account route needs a session."""
    client = await clients()
    body = {"password": TEST_PASSWORD, "code": "123456"}
    response = await client.request(method, BASE + route, json=body if method == "POST" else None)
    assert (response.status_code, error_code(response)) == (401, "auth.not_authenticated")


async def test_turn_on(clients: Any, owner_engine: AsyncEngine, evaluator_a: SeededUser) -> None:
    """The password starts it, a code confirms it, and the next sign-in asks for a code."""
    client = await clients()
    await login(client, evaluator_a)
    started = await start(client)
    assert set(started.json()) == {"secret", "qr_data_uri"}
    assert started.json()["qr_data_uri"].startswith("data:image/svg+xml")
    # Nothing is on before the first code.
    assert (await client.get(BASE)).json()["enabled"] is False
    confirmed = await confirm(client, code_for(started.json()["secret"], -1))
    assert confirmed.status_code == 200, confirmed.text
    assert set(confirmed.json()) == {"recovery_codes"}
    assert len(set(confirmed.json()["recovery_codes"])) == 10
    assert (await client.get(BASE)).json() == {
        "enabled": True,
        "required": False,
        "recovery_codes_left": 10,
    }
    audited = await audit_actions(owner_engine, evaluator_a.org_id, "auth.mfa_enabled")
    assert len(audited) == 1
    other = await clients()
    assert (await login(other, evaluator_a)).json() == {"status": "mfa_code"}
    code = code_for(started.json()["secret"], 1)
    assert (await post_code(other, "verify", code)).status_code == 200


@pytest.mark.parametrize("route", ["enrollment", "recovery-codes", "disable"])
async def test_wrong_password(
    route: str, clients: Any, owner_engine: AsyncEngine, evaluator_a: SeededUser
) -> None:
    """A wrong password changes nothing and does not touch the count of wrong codes."""
    client = await clients()
    await login(client, evaluator_a)
    secret, _ = await turn_on(client)
    before = await user_rows(owner_engine, evaluator_a)
    response = await post(client, route, password=WRONG_PASSWORD, code=wrong_code(secret))
    assert (response.status_code, error_code(response)) == (401, "auth.invalid_credentials")
    assert await user_rows(owner_engine, evaluator_a) == before
    state = await credential_state(owner_engine, evaluator_a.org_id, evaluator_a.user_id)
    assert state.failed_attempts == 0
    # No setup was started either.
    assert error_code(await confirm(client, "123456")) == "auth.mfa_enrollment_expired"


async def test_wrong_passwords_share_the_sign_in_limit(
    clients: Any, evaluator_a: SeededUser
) -> None:
    """Guessing a password here uses up the attempts of the sign-in page, and the reverse."""
    client = await clients()
    await login(client, evaluator_a)
    for _ in range(5):
        response = await post(client, "enrollment", password=WRONG_PASSWORD)
        assert response.status_code == 401
    # Blocked here even with the right password, and at the sign-in as well.
    blocked = await start(client)
    assert (blocked.status_code, error_code(blocked)) == (429, "auth.too_many_attempts")
    assert 0 < int(blocked.headers["Retry-After"]) <= 300
    assert (await login(client, evaluator_a)).status_code == 429


async def test_wrong_code_while_confirming_is_not_counted(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """The new secret is on the person's own screen, so a typing mistake costs nothing."""
    client = await clients()
    secret, _ = await sign_in_with_mfa(client, org_a)
    started = await start(client, await fresh_code(owner_engine, org_a, secret))
    new_secret = started.json()["secret"]
    for _ in range(6):
        response = await confirm(client, wrong_code(new_secret))
        assert (response.status_code, error_code(response)) == (401, "auth.mfa_invalid_code")
    state = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert (state.failed_attempts, state.locked_until) == (0, None)
    assert (await confirm(client, code_for(new_secret))).status_code == 200


async def test_replace(clients: Any, owner_engine: AsyncEngine, org_a: SeededUser) -> None:
    """The old authenticator works until the new one is confirmed, and not afterwards."""
    client, other = await clients(), await clients()
    secret, old_codes = await sign_in_with_mfa(client, org_a)
    started = await start(client, await fresh_code(owner_engine, org_a, secret))
    new_secret = started.json()["secret"]
    assert new_secret != secret
    await login(other, org_a)
    old_code = await fresh_code(owner_engine, org_a, secret)
    assert (await post_code(other, "verify", old_code)).status_code == 200
    confirmed = await confirm(client, code_for(new_secret, -1))
    assert confirmed.status_code == 200, confirmed.text
    new_codes = confirmed.json()["recovery_codes"]
    assert await unused_code_hashes(owner_engine, org_a) == {
        hash_recovery_code(code) for code in new_codes
    }
    # At the next sign-in only what belongs to the new authenticator works.
    await login(other, org_a)
    for dead in (code_for(secret, 1), old_codes[0]):
        assert error_code(await post_code(other, "verify", dead)) == "auth.mfa_invalid_code"
    assert (await post_code(other, "verify", code_for(new_secret, 1))).status_code == 200
    audited = await audit_actions(owner_engine, org_a.org_id, "auth.mfa_replaced")
    assert [row.data for row in audited] == [{}]


async def test_replace_needs_a_code(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Without a code nothing starts, and wrong ones lock this page and the sign-in."""
    client, other = await clients(), await clients()
    secret, codes = await sign_in_with_mfa(client, org_a)
    missing = await start(client)
    assert (missing.status_code, error_code(missing)) == (409, "auth.mfa_state_changed")
    for count in range(1, 6):
        wrong = await start(client, wrong_code(secret))
        assert (wrong.status_code, error_code(wrong)) == (401, "auth.mfa_invalid_code")
        state = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
        assert state.failed_attempts == count
    locked = await start(client, codes[0])
    assert (locked.status_code, error_code(locked)) == (429, "auth.mfa_locked")
    assert 0 < int(locked.headers["Retry-After"]) <= 300
    await login(other, org_a)
    assert error_code(await post_code(other, "verify", codes[0])) == "auth.mfa_locked"


async def test_setup_expires(clients: Any, owner_engine: AsyncEngine, org_a: SeededUser) -> None:
    """After 15 minutes the started setup is gone and the old authenticator still works."""
    client = await clients()
    secret, _ = await sign_in_with_mfa(client, org_a)
    started = await start(client, await fresh_code(owner_engine, org_a, secret))
    found = await rows(
        owner_engine,
        org_a.org_id,
        "SELECT EXTRACT(EPOCH FROM pending_mfa_expires_at - now()) AS left FROM sessions",
    )
    assert 14 * 60 < found[0].left <= 15 * 60
    await rows(
        owner_engine,
        org_a.org_id,
        "UPDATE sessions SET pending_mfa_expires_at = now() - interval '1 second'",
    )
    before = await stored_secret(owner_engine, org_a)
    late = await confirm(client, code_for(started.json()["secret"]))
    assert (late.status_code, error_code(late)) == (409, "auth.mfa_enrollment_expired")
    assert await stored_secret(owner_engine, org_a) == before


async def test_setup_belongs_to_its_session(clients: Any, evaluator_a: SeededUser) -> None:
    """Another session of the same user cannot confirm what it did not start."""
    client, other = await clients(), await clients()
    await login(client, evaluator_a)
    await login(other, evaluator_a)
    secret = (await start(client)).json()["secret"]
    assert error_code(await confirm(other, code_for(secret))) == "auth.mfa_enrollment_expired"
    assert (await confirm(client, code_for(secret))).status_code == 200


async def test_password_only_setup_never_replaces_an_authenticator(
    clients: Any, owner_engine: AsyncEngine, evaluator_a: SeededUser
) -> None:
    """An authenticator that appeared since the start is not replaced without its code."""
    client = await clients()
    await login(client, evaluator_a)
    secret = (await start(client)).json()["secret"]
    await rows(
        owner_engine,
        evaluator_a.org_id,
        "INSERT INTO mfa_credentials (org_id, user_id, secret, last_time_step) "
        "VALUES (:org_id, :user_id, 'set up elsewhere', 0)",
        org_id=evaluator_a.org_id,
        user_id=evaluator_a.user_id,
    )
    response = await confirm(client, code_for(secret))
    assert (response.status_code, error_code(response)) == (409, "auth.mfa_enrollment_expired")
    assert await stored_secret(owner_engine, evaluator_a) == b"set up elsewhere"


async def test_new_recovery_codes(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A new set replaces the old one; a recovery code is good enough to ask for it."""
    client = await clients()
    _, old_codes = await sign_in_with_mfa(client, org_a)
    response = await post(client, "recovery-codes", password=TEST_PASSWORD, code=old_codes[0])
    assert response.status_code == 200, response.text
    assert set(response.json()) == {"recovery_codes"}
    new_codes = response.json()["recovery_codes"]
    assert not set(new_codes) & set(old_codes)
    assert (await user_rows(owner_engine, org_a))["mfa_recovery_codes"] == 10
    other = await clients()
    await login(other, org_a)
    assert error_code(await post_code(other, "verify", old_codes[1])) == "auth.mfa_invalid_code"
    assert (await post_code(other, "verify", new_codes[0])).status_code == 200
    audited = await audit_actions(owner_engine, org_a.org_id, "auth.recovery_codes_created")
    assert [row.data for row in audited] == [{"second_factor": "recovery_code"}]


async def test_turn_off(clients: Any, owner_engine: AsyncEngine, evaluator_a: SeededUser) -> None:
    """Everything about the authenticator goes, and the password alone signs in again."""
    client = await clients()
    await login(client, evaluator_a)
    secret, _ = await turn_on(client)
    response = await post(client, "disable", password=TEST_PASSWORD, code=code_for(secret))
    assert response.status_code == 204, response.text
    assert response.content == b""
    assert await user_rows(owner_engine, evaluator_a) == {
        "mfa_credentials": 0,
        "mfa_recovery_codes": 0,
        "login_challenges": 0,
        "sessions": 1,
    }
    found = await rows(owner_engine, evaluator_a.org_id, "SELECT mfa_verified_at FROM sessions")
    assert found[0].mfa_verified_at is None
    audited = await audit_actions(owner_engine, evaluator_a.org_id, "auth.mfa_disabled")
    assert [row.data for row in audited] == [{"second_factor": "totp"}]
    other = await clients()
    assert (await login(other, evaluator_a)).json()["status"] == "signed_in"


async def test_turn_off_is_refused_when_required(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A user who must use MFA cannot turn it off, and the refusal spends no code."""
    client = await clients()
    secret, codes = await sign_in_with_mfa(client, org_a)
    before = await user_rows(owner_engine, org_a)
    code = await fresh_code(owner_engine, org_a, secret)
    response = await post(client, "disable", password=TEST_PASSWORD, code=code)
    assert (response.status_code, error_code(response)) == (409, "auth.mfa_required")
    assert await user_rows(owner_engine, org_a) == before
    state = await credential_state(owner_engine, org_a.org_id, org_a.user_id)
    assert state.last_time_step == 0
    assert len(await unused_code_hashes(owner_engine, org_a)) == len(codes)


async def test_owner_turns_off_where_it_is_not_required(
    test_settings: Settings, frozen_clock: None, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """With the requirement off (dev, demo) even an owner may turn MFA off."""
    async with client_with(test_settings) as client:
        await login(client, org_a)
        secret, _ = await turn_on(client)
        assert (await client.get(BASE)).json()["required"] is False
        response = await post(client, "disable", password=TEST_PASSWORD, code=code_for(secret))
        assert response.status_code == 204, response.text


@pytest.mark.parametrize("route", ["recovery-codes", "disable"])
async def test_no_authenticator_to_act_on(
    route: str, clients: Any, evaluator_a: SeededUser
) -> None:
    """A page left open after MFA was turned off elsewhere is told to reload."""
    client = await clients()
    await login(client, evaluator_a)
    response = await post(client, route, password=TEST_PASSWORD, code="123456")
    assert (response.status_code, error_code(response)) == (409, "auth.mfa_state_changed")


@pytest.mark.parametrize("change", CHANGES)
async def test_every_change_rotates_the_session(
    change: str, clients: Any, owner_engine: AsyncEngine, evaluator_a: SeededUser
) -> None:
    """The old token and the other devices are signed out; this session keeps its end."""
    client, other, thief = await clients(), await clients(), await clients()
    await login(client, evaluator_a)
    secret = "" if change == "enable" else (await turn_on(client))[0]
    await login(other, evaluator_a)
    # With MFA on, the other device needs a code for its session.
    if change != "enable":
        code = await fresh_code(owner_engine, evaluator_a, secret)
        assert (await post_code(other, "verify", code)).status_code == 200
    old_token = client.cookies[SESSION_COOKIE]
    thief.cookies.set(SESSION_COOKIE, old_token)
    assert (await thief.get(BASE)).status_code == 200
    query = "SELECT max(expires_at) AS ends FROM sessions WHERE token_hash = sha256(:token)"
    before = await rows(owner_engine, evaluator_a.org_id, query, token=old_token.encode())
    response = await change_mfa(change, client, owner_engine, evaluator_a, secret)
    assert response.status_code in (200, 204), response.text
    new_token = client.cookies[SESSION_COOKIE]
    assert new_token != old_token
    assert (await client.get(BASE)).status_code == 200
    assert (await thief.get(BASE)).status_code == 401
    assert (await other.get(BASE)).status_code == 401
    after = await rows(owner_engine, evaluator_a.org_id, query, token=new_token.encode())
    assert after == before
    verified = await rows(owner_engine, evaluator_a.org_id, "SELECT mfa_verified_at FROM sessions")
    assert [row.mfa_verified_at is not None for row in verified] == [change != "disable"]


@pytest.mark.parametrize("change", CHANGES)
async def test_a_waiting_sign_in_ends_with_every_change(
    change: str, clients: Any, owner_engine: AsyncEngine, evaluator_a: SeededUser
) -> None:
    """The login challenge that another browser holds is gone after a change."""
    client = await clients()
    await login(client, evaluator_a)
    secret = "" if change == "enable" else (await turn_on(client))[0]
    await rows(
        owner_engine,
        evaluator_a.org_id,
        "INSERT INTO login_challenges (org_id, user_id, token_hash, purpose, expires_at) "
        "VALUES (:org_id, :user_id, 'waiting', 'code', now() + interval '5 minutes')",
        org_id=evaluator_a.org_id,
        user_id=evaluator_a.user_id,
    )
    response = await change_mfa(change, client, owner_engine, evaluator_a, secret)
    assert response.status_code in (200, 204), response.text
    assert (await user_rows(owner_engine, evaluator_a))["login_challenges"] == 0


async def test_used_code_is_refused(clients: Any, org_a: SeededUser) -> None:
    """The code that signed in a moment ago does not prove anything a second time."""
    client = await clients()
    secret, _ = await sign_in_with_mfa(client, org_a)
    response = await start(client, code_for(secret, 1))
    assert (response.status_code, error_code(response)) == (401, "auth.mfa_invalid_code")


async def test_two_browsers_at_once(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Of two simultaneous changes at most one wins, and only the winner's codes work."""
    client, other = await clients(), await clients()
    _, codes = await sign_in_with_mfa(client, org_a)
    await login(other, org_a)
    assert (await post_code(other, "verify", codes[0])).status_code == 200
    answers = await asyncio.gather(
        post(client, "recovery-codes", password=TEST_PASSWORD, code=codes[1]),
        post(other, "recovery-codes", password=TEST_PASSWORD, code=codes[2]),
    )
    winners = [answer for answer in answers if answer.status_code == 200]
    assert len(winners) == 1, [answer.text for answer in answers]
    loser = next(answer for answer in answers if answer.status_code != 200)
    # Signed out by the winner, or ended by the database as the victim of a deadlock.
    assert loser.status_code in (401, 503), loser.text
    assert await unused_code_hashes(owner_engine, org_a) == {
        hash_recovery_code(code) for code in winners[0].json()["recovery_codes"]
    }


async def test_a_setup_ends_after_ten_wrong_codes(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A stolen session cannot guess its way through a setup its owner left open."""
    client = await clients()
    secret, _ = await sign_in_with_mfa(client, org_a)
    started = await start(client, await fresh_code(owner_engine, org_a, secret))
    new_secret = started.json()["secret"]
    before = await stored_secret(owner_engine, org_a)
    for _ in range(9):
        assert error_code(await confirm(client, wrong_code(new_secret))) == "auth.mfa_invalid_code"
    tenth = await confirm(client, wrong_code(new_secret))
    assert (tenth.status_code, error_code(tenth)) == (409, "auth.mfa_enrollment_expired")
    # Now even the right code is too late.
    late = await confirm(client, code_for(new_secret))
    assert error_code(late) == "auth.mfa_enrollment_expired"
    assert await stored_secret(owner_engine, org_a) == before
    # A new setup starts counting from zero.
    again = await start(client, await fresh_code(owner_engine, org_a, secret))
    newest = again.json()["secret"]
    assert error_code(await confirm(client, wrong_code(newest))) == "auth.mfa_invalid_code"
    assert (await confirm(client, code_for(newest))).status_code == 200


async def test_two_browsers_turn_on_at_once(
    clients: Any, owner_engine: AsyncEngine, evaluator_a: SeededUser
) -> None:
    """With no authenticator to lock yet, one still wins and the other gets a known answer."""
    client, other = await clients(), await clients()
    started = []
    for browser in (client, other):
        await login(browser, evaluator_a)
        started.append((browser, (await start(browser)).json()["secret"]))
    answers = await asyncio.gather(
        *(confirm(browser, code_for(secret)) for browser, secret in started)
    )
    winners = [answer for answer in answers if answer.status_code == 200]
    assert len(winners) == 1, [answer.text for answer in answers]
    loser = next(answer for answer in answers if answer.status_code != 200)
    assert loser.status_code in (401, 409, 503), loser.text
    assert await unused_code_hashes(owner_engine, evaluator_a) == {
        hash_recovery_code(code) for code in winners[0].json()["recovery_codes"]
    }


async def test_one_session_twice_at_once(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """The second of two requests on one session finds its token replaced and changes nothing."""
    client, twin = await clients(), await clients()
    _, codes = await sign_in_with_mfa(client, org_a)
    twin.cookies.set(SESSION_COOKIE, client.cookies[SESSION_COOKIE])
    answers = await asyncio.gather(
        post(client, "recovery-codes", password=TEST_PASSWORD, code=codes[1]),
        post(twin, "recovery-codes", password=TEST_PASSWORD, code=codes[2]),
    )
    assert sorted(answer.status_code for answer in answers) == [200, 401]
    winner = next(answer for answer in answers if answer.status_code == 200)
    assert await unused_code_hashes(owner_engine, org_a) == {
        hash_recovery_code(code) for code in winner.json()["recovery_codes"]
    }
    # The winner's session is still there.
    assert (await user_rows(owner_engine, org_a))["sessions"] == 1


async def test_change_of_a_session_that_is_gone_is_undone(
    clients: Any, owner_engine: AsyncEngine, mfa_settings: Settings, org_a: SeededUser
) -> None:
    """A request that got in before its token was replaced fails as a whole, right code or not."""
    client = await clients()
    secret, _ = await sign_in_with_mfa(client, org_a)
    code = await fresh_code(owner_engine, org_a, secret)
    before = await unused_code_hashes(owner_engine, org_a)
    cipher = SecretCipher(mfa_settings.mfa_encryption_keys.get_secret_value())
    check = PasswordCheck(TEST_PASSWORD, "127.0.0.1", LoginRateLimiter())
    with pytest.raises(AppError) as caught:
        async with session_factory_for(owner_engine)() as session, session.begin():
            await set_org_context(session, org_a.org_id)
            principal = await load_principal(session, org_a.user_id, org_a.org_id)
            stale = mfa_account.account_for(principal, "replaced-token", mfa_required=True)
            await mfa_account.create_recovery_codes(session, stale, check, code, cipher)
    assert caught.value.code == "auth.not_authenticated"
    assert await unused_code_hashes(owner_engine, org_a) == before
    assert (await client.get(BASE)).status_code == 200


@pytest.mark.parametrize("change", CHANGES[1:])
async def test_other_users_are_untouched(
    change: str,
    clients: Any,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    evaluator_a: SeededUser,
) -> None:
    """Row-level security does not separate colleagues; the user filters have to."""
    colleague = await clients()
    await sign_in_with_mfa(colleague, org_a)
    before = await user_rows(owner_engine, org_a), await stored_secret(owner_engine, org_a)
    client = await clients()
    await login(client, evaluator_a)
    secret, _ = await turn_on(client)
    response = await change_mfa(change, client, owner_engine, evaluator_a, secret)
    assert response.status_code in (200, 204), response.text
    after = await user_rows(owner_engine, org_a), await stored_secret(owner_engine, org_a)
    assert after == before
    assert (await colleague.get(BASE)).status_code == 200


async def test_answers_hold_no_secrets_and_are_not_cached(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """No answer is cached, and neither logs nor the audit trail hold anything secret."""
    client = await clients()
    secret, codes = await sign_in_with_mfa(client, org_a)
    with structlog.testing.capture_logs() as events:
        started = await start(client, codes[0])
        new_secret = started.json()["secret"]
        confirmed = await confirm(client, code_for(new_secret, -1))
        created = await post(
            client, "recovery-codes", password=TEST_PASSWORD, code=code_for(new_secret)
        )
        answers = [
            await client.get(BASE),
            started,
            await confirm(client, "123456"),
            confirmed,
            created,
            await post(client, "recovery-codes", password=WRONG_PASSWORD, code="123456"),
            await post(client, "disable", password=TEST_PASSWORD, code="123456"),
            await post(client, "enrollment", password=TEST_PASSWORD, code="9" * 65),
        ]
    assert [answer.status_code for answer in answers] == [200, 200, 409, 200, 200, 401, 409, 422]
    for answer in answers:
        assert answer.headers["Cache-Control"] == "no-store", answer.url
    audited = await rows(
        owner_engine,
        org_a.org_id,
        "SELECT string_agg(data::text, ' ') AS everything FROM audit_log",
    )
    kept = audited[0].everything + repr(events)
    sensitive = [
        TEST_PASSWORD,
        WRONG_PASSWORD,
        secret,
        new_secret,
        *codes,
        *confirmed.json()["recovery_codes"],
        *created.json()["recovery_codes"],
        code_for(new_secret, -1),
        client.cookies[SESSION_COOKIE],
    ]
    for value in sensitive:
        assert value not in kept
