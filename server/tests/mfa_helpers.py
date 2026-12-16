"""Helpers of the multi-factor tests: codes at a fixed time, sign-in steps and row checks."""

from datetime import timedelta
from typing import Any
from uuid import UUID

import httpx
import pyotp
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.db import session_factory_for, set_org_context
from tests.conftest import FIXED_NOW, SeededUser

STEP_SECONDS = 30
OWNER_USERNAME = "a@x.test"
USER_TABLES = ("mfa_credentials", "mfa_recovery_codes", "login_challenges", "sessions")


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
        "/api/auth/login", json={"username": user.username, "password": user.password}
    )


async def post_code(client: httpx.AsyncClient, route: str, code: str) -> httpx.Response:
    """POST a code to /api/auth/mfa/<route>."""
    return await client.post(f"/api/auth/mfa/{route}", json={"code": code})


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


async def sign_in_with_mfa(client: httpx.AsyncClient, user: SeededUser) -> tuple[str, list[str]]:
    """Set MFA up and stay signed in; return the secret and the recovery codes."""
    secret, codes = await enroll_with_codes(client, user)
    assert (await login(client, user)).json() == {"status": "mfa_code"}
    assert (await post_code(client, "verify", code_for(secret, 1))).status_code == 200
    return secret, codes


async def user_rows(owner_engine: AsyncEngine, user: SeededUser) -> dict[str, int]:
    """How many rows of each MFA-related table belong to the user."""
    counts = {}
    # The table names come from the fixed tuple above, never from input.
    for table in USER_TABLES:
        found = await rows(
            owner_engine,
            user.org_id,
            f"SELECT count(*) AS total FROM {table} WHERE user_id = :user_id",
            user_id=user.user_id,
        )
        counts[table] = found[0].total
    return counts
