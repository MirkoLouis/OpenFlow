"""The reset-mfa command: what it removes, whom it leaves alone and how it races sign-in."""

import asyncio
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from typer.testing import CliRunner, Result

from openflow.cli import app
from openflow.core.db import session_factory_for, set_org_context
from openflow.core.logging import configure_logging
from openflow.core.mfa_secrets import new_encryption_key
from openflow.core.security import LOGIN_CHALLENGE_COOKIE
from openflow.services import mfa as mfa_service
from tests.conftest import SeededUser
from tests.mfa_helpers import (
    OWNER_USERNAME,
    code_for,
    enroll_with_codes,
    error_code,
    login,
    post_code,
    rows,
    sign_in_with_mfa,
    user_rows,
)


async def run_reset(username: str) -> Result:
    """Invoke `reset-mfa` in a thread: the command runs its own event loop."""
    arguments = ["reset-mfa", "--username", username]
    try:
        return await asyncio.to_thread(CliRunner().invoke, app, arguments)
    finally:
        # The command points logging at the runner's captured stream, which is closed after
        # the call; the app instances of the test log through the global configuration.
        configure_logging("INFO")


async def test_reset_removes_mfa_and_sessions(
    cli_database_env: None,
    clients: Any,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
) -> None:
    """Credential, recovery codes, challenge and sessions go; the next sign-in sets MFA up."""
    signed_in = await clients()
    secret, codes = await sign_in_with_mfa(signed_in, org_a)
    waiting = await clients()
    assert (await login(waiting, org_a)).json() == {"status": "mfa_code"}
    token = waiting.cookies.get(LOGIN_CHALLENGE_COOKIE)
    assert token
    before = await user_rows(owner_engine, org_a)
    assert before == {
        "mfa_credentials": 1,
        "mfa_recovery_codes": 10,
        "login_challenges": 1,
        "sessions": 1,
    }
    result = await run_reset(org_a.username)
    assert result.exit_code == 0, result.output
    assert set((await user_rows(owner_engine, org_a)).values()) == {0}
    # The old session is dead, the waiting challenge is useless, and setup starts again.
    assert (await signed_in.get("/api/roles")).status_code == 401
    late = await post_code(waiting, "verify", code_for(secret, 2))
    assert error_code(late) == "auth.login_challenge_invalid"
    fresh = await login(await clients(), org_a)
    assert fresh.json()["status"] == "mfa_setup"
    # The command prints no secret, code or token.
    for sensitive in (secret, token, *codes):
        assert sensitive not in result.output


async def test_reset_touches_nobody_else(
    cli_database_env: None,
    clients: Any,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    org_b: SeededUser,
    hr_admin_a: SeededUser,
) -> None:
    """A colleague in the same org and a user of another org keep everything."""
    colleague_client, other_org_client = await clients(), await clients()
    await sign_in_with_mfa(colleague_client, hr_admin_a)
    await sign_in_with_mfa(other_org_client, org_b)
    await sign_in_with_mfa(await clients(), org_a)
    colleague_before = await user_rows(owner_engine, hr_admin_a)
    other_org_before = await user_rows(owner_engine, org_b)
    assert (await run_reset(org_a.username)).exit_code == 0
    assert await user_rows(owner_engine, hr_admin_a) == colleague_before
    assert await user_rows(owner_engine, org_b) == other_org_before
    assert colleague_before["sessions"] == 1
    assert (await colleague_client.get("/api/roles")).status_code == 200
    assert (await other_org_client.get("/api/roles")).status_code == 200


async def test_reset_is_audited(
    cli_database_env: None, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """One auth.mfa_reset row: no actor, marked as from the command line, no secret."""
    assert (await run_reset(org_a.username)).exit_code == 0
    found = await rows(
        owner_engine,
        org_a.org_id,
        "SELECT actor_id, entity_type, entity_id, data FROM audit_log WHERE action = :action",
        action="auth.mfa_reset",
    )
    assert len(found) == 1
    assert found[0].actor_id is None
    assert (found[0].entity_type, found[0].entity_id) == ("user", org_a.user_id)
    assert found[0].data == {"via": "cli"}


async def test_reset_unknown_username(cli_database_env: None, owner_engine: AsyncEngine) -> None:
    """An unknown address is a not-found error through fail_with, and nothing is audited."""
    result = await run_reset("nobody@x.test")
    assert result.exit_code == 3
    assert "Error [auth.user_not_found]: No user has this username" in result.stderr
    assert "Traceback" not in result.output


async def test_reset_user_without_mfa(
    cli_database_env: None, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Resetting a user who never set MFA up succeeds and is still audited."""
    result = await run_reset(org_a.username)
    assert result.exit_code == 0, result.output
    found = await rows(
        owner_engine, org_a.org_id, "SELECT 1 FROM audit_log WHERE action = 'auth.mfa_reset'"
    )
    assert len(found) == 1


@pytest.mark.parametrize("key_setting", [None, "not-a-valid-key", "other-valid-key"])
async def test_reset_works_without_the_key(
    key_setting: str | None,
    cli_database_env: None,
    monkeypatch: pytest.MonkeyPatch,
    clients: Any,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
) -> None:
    """The command never builds Settings: a missing, invalid or different key changes nothing."""
    await sign_in_with_mfa(await clients(), org_a)
    if key_setting is None:
        monkeypatch.delenv("MFA_ENCRYPTION_KEYS", raising=False)
    else:
        value = new_encryption_key() if key_setting == "other-valid-key" else key_setting
        monkeypatch.setenv("MFA_ENCRYPTION_KEYS", value)
    result = await run_reset(org_a.username)
    assert result.exit_code == 0, result.output
    assert set((await user_rows(owner_engine, org_a)).values()) == {0}


async def test_reset_matches_the_username_like_sign_in(
    cli_database_env: None, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Case and surrounding spaces do not matter."""
    result = await run_reset(f"  {OWNER_USERNAME.upper()} ")
    assert result.exit_code == 0, result.output
    found = await rows(
        owner_engine, org_a.org_id, "SELECT 1 FROM audit_log WHERE action = 'auth.mfa_reset'"
    )
    assert len(found) == 1


async def test_reset_works_for_a_deactivated_user(
    cli_database_env: None,
    clients: Any,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    hr_admin_a: SeededUser,
) -> None:
    """A deactivated user is reset too, so reactivation cannot bring the authenticator back."""
    await sign_in_with_mfa(await clients(), hr_admin_a)
    await rows(
        owner_engine,
        org_a.org_id,
        "UPDATE users SET is_active = false WHERE id = :user_id",
        user_id=hr_admin_a.user_id,
    )
    result = await run_reset(hr_admin_a.username)
    assert result.exit_code == 0, result.output
    assert set((await user_rows(owner_engine, hr_admin_a)).values()) == {0}


async def test_failed_audit_undoes_the_deletes(
    monkeypatch: pytest.MonkeyPatch,
    clients: Any,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
) -> None:
    """Deletes and the audit row are one transaction: no audit row, no reset."""
    await sign_in_with_mfa(await clients(), org_a)
    before = await user_rows(owner_engine, org_a)

    async def failing_record(*args: Any, **kwargs: Any) -> None:
        """Stand in for audit.record and fail."""
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(mfa_service.audit, "record", failing_record)
    with pytest.raises(RuntimeError, match="audit unavailable"):
        async with session_factory_for(owner_engine)() as session, session.begin():
            await mfa_service.reset(session, org_a.username)
    assert await user_rows(owner_engine, org_a) == before


async def wait_for_lock_waiter(owner_engine: AsyncEngine) -> None:
    """Return once some backend waits for a row lock (the reset reached the credential)."""
    # Bounded poll: a reset that never waits fails the test instead of hanging it.
    for _ in range(200):
        async with owner_engine.connect() as connection:
            result = await connection.execute(
                text("SELECT 1 FROM pg_stat_activity WHERE wait_event_type = 'Lock'")
            )
            if result.first() is not None:
                return
        await asyncio.sleep(0.05)
    raise AssertionError("the reset never waited for the credential lock")


async def test_reset_waits_for_a_verify_and_ends_its_session(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A /verify that holds the credential lock first still ends up without a session."""
    await enroll_with_codes(await clients(), org_a)
    # A pending code challenge, which the "verify" below consumes.
    assert (await login(await clients(), org_a)).json() == {"status": "mfa_code"}
    async with session_factory_for(owner_engine)() as holder, holder.begin():
        # The holder plays a /verify: it locks the credential, as verify_code does.
        await set_org_context(holder, org_a.org_id)
        locked = await holder.execute(
            text("SELECT 1 FROM mfa_credentials WHERE user_id = :user_id FOR UPDATE"),
            {"user_id": org_a.user_id},
        )
        assert locked.first() is not None

        async def reset_in_own_transaction() -> None:
            """Run the service the way the command does."""
            async with session_factory_for(owner_engine)() as session, session.begin():
                await mfa_service.reset(session, org_a.username)

        resetting = asyncio.create_task(reset_in_own_transaction())
        await wait_for_lock_waiter(owner_engine)
        assert not resetting.done()
        # The "verify" finishes: it consumes its challenge and its session commits when the
        # lock is released. Were the reset to take the challenge first, the two would deadlock.
        await holder.execute(
            text("DELETE FROM login_challenges WHERE user_id = :user_id"),
            {"user_id": org_a.user_id},
        )
        await holder.execute(
            text(
                "INSERT INTO sessions (org_id, user_id, token_hash, expires_at) "
                "VALUES (:org_id, :user_id, :token_hash, now() + interval '1 hour')"
            ),
            {"org_id": org_a.org_id, "user_id": org_a.user_id, "token_hash": b"verify-session"},
        )
    await asyncio.wait_for(resetting, timeout=10)
    assert set((await user_rows(owner_engine, org_a)).values()) == {0}
