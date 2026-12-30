"""The first owner's question: whether their own account needs MFA."""

import asyncio
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.config import Settings
from openflow.core.security import LOGIN_CHALLENGE_COOKIE, SESSION_COOKIE
from openflow.repositories import login_challenges as challenges_repository
from openflow.repositories import users as users_repository
from tests.concurrency_helpers import FAILSAFE_SECONDS, done_or_blocked, pause_after
from tests.conftest import LoginAs, OrgUsers, SeededUser, client_with, seed_org
from tests.mfa_helpers import (
    audit_actions,
    code_for,
    enroll,
    error_code,
    login,
    post_code,
    rows,
    user_rows,
)
from tests.test_mfa_per_user import set_policy, stored_policy
from tests.test_temporary_password import choose, make_temporary
from tests.test_users import edit, give_roles

ROUTE = "/api/auth/mfa-choice"
ASKED = {"status": "mfa_choice"}
INVALID = (401, "auth.login_challenge_invalid")


@pytest_asyncio.fixture
async def new_owner(owner_engine: AsyncEngine) -> SeededUser:
    """The owner of an organization as create-org leaves it."""
    return await seed_org(owner_engine, slug="org-new", username="ada", answered=False)


async def answer(client: httpx.AsyncClient, required: Any) -> httpx.Response:
    """Answer the question."""
    return await client.post(ROUTE, json={"required": required})


def refusal(response: httpx.Response) -> tuple[int, str]:
    """Status and code of an error answer."""
    return response.status_code, error_code(response)


async def policy_of(owner_engine: AsyncEngine, user: SeededUser) -> Any:
    """The stored setting and the mark."""
    return await stored_policy(owner_engine, user.org_id, user.user_id)


async def test_the_first_sign_in_asks_before_any_session(
    clients: Any, owner_engine: AsyncEngine, new_owner: SeededUser
) -> None:
    """Closing the page changes nothing: the next sign-in asks again."""
    for _ in range(2):
        page = await clients()
        response = await login(page, new_owner)
        assert response.json() == ASKED
        assert response.headers["cache-control"] == "no-store"
        assert SESSION_COOKIE not in page.cookies
        assert (await page.get("/api/auth/me")).status_code == 401
    assert (await user_rows(owner_engine, new_owner))["sessions"] == 0
    assert await policy_of(owner_engine, new_owner) == ("roles", True)


@pytest.mark.parametrize(
    ("required", "policy", "next_step"),
    [(True, "required", "mfa_setup"), (False, "not_required", "signed_in")],
)
async def test_the_answer_is_stored_and_asked_only_once(
    required: bool,
    policy: str,
    next_step: str,
    clients: Any,
    owner_engine: AsyncEngine,
    new_owner: SeededUser,
) -> None:
    """The sign-in goes on by the answer, and so does the next one."""
    page = await clients()
    await login(page, new_owner)
    answered = await answer(page, required)
    assert answered.status_code == 200, answered.text
    assert answered.json()["status"] == next_step
    assert answered.headers["cache-control"] == "no-store"
    assert await policy_of(owner_engine, new_owner) == (policy, False)
    assert (await page.get("/api/auth/me")).status_code == (401 if required else 200)
    assert (await login(await clients(), new_owner)).json()["status"] == next_step
    audited = await rows(
        owner_engine,
        new_owner.org_id,
        "SELECT actor_id, entity_id, data FROM audit_log WHERE action = 'user.mfa_policy_chosen'",
    )
    assert [tuple(row) for row in audited] == [
        (
            new_owner.user_id,
            new_owner.user_id,
            {"mfa_policy_before": "roles", "mfa_policy_after": policy},
        )
    ]


async def test_requiring_leads_through_the_setup_to_a_session(
    clients: Any, new_owner: SeededUser
) -> None:
    """The setup follows in the same sign-in."""
    page = await clients()
    await login(page, new_owner)
    secret = (await answer(page, True)).json()["secret"]
    assert (await post_code(page, "setup", code_for(secret))).status_code == 200
    assert (await page.get("/api/auth/me")).status_code == 200


async def test_a_second_answer_changes_nothing(
    clients: Any, owner_engine: AsyncEngine, new_owner: SeededUser
) -> None:
    """Two tabs share the cookie; the later answer is refused."""
    page = await clients()
    await login(page, new_owner)
    challenge = page.cookies.get(LOGIN_CHALLENGE_COOKIE)
    assert (await answer(page, False)).status_code == 200
    other = await clients()
    other.cookies.set(LOGIN_CHALLENGE_COOKIE, challenge)
    assert refusal(await answer(other, True)) == INVALID
    assert await policy_of(owner_engine, new_owner) == ("not_required", False)


async def test_two_answers_at_once(
    clients: Any,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    new_owner: SeededUser,
) -> None:
    """The second waits for the first and is then refused."""
    page, other = await clients(), await clients()
    await login(page, new_owner)
    other.cookies.set(LOGIN_CHALLENGE_COOKIE, page.cookies.get(LOGIN_CHALLENGE_COOKIE))
    held, resume = pause_after(monkeypatch, challenges_repository, "lock_live")
    first = asyncio.create_task(answer(page, False))
    await asyncio.wait_for(held.wait(), FAILSAFE_SECONDS)
    second = asyncio.create_task(answer(other, True))
    state = await done_or_blocked(owner_engine, new_owner.org_id, second)
    resume.set()
    stored, refused = await first, await second
    assert state == "blocked"
    assert stored.status_code == 200, stored.text
    assert refusal(refused) == INVALID
    assert await policy_of(owner_engine, new_owner) == ("not_required", False)
    assert len(await audit_actions(owner_engine, new_owner.org_id, "user.mfa_policy_chosen")) == 1


async def test_an_admins_decision_wins_over_an_open_question(
    clients: Any, owner_engine: AsyncEngine, new_owner: SeededUser
) -> None:
    """The setting was changed while the page was open."""
    page = await clients()
    await login(page, new_owner)
    await set_policy(owner_engine, new_owner, "required")
    assert refusal(await answer(page, False)) == INVALID
    assert await policy_of(owner_engine, new_owner) == ("required", False)


async def test_an_answer_waits_for_an_admin_who_is_deciding(
    login_as: LoginAs,
    clients: Any,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """The admin's change is written but not committed when the answer arrives."""
    asked = org_users[("a", "owner")]
    await rows(
        owner_engine,
        asked.org_id,
        "UPDATE users SET mfa_choice_pending = true WHERE id = :id",
        id=asked.user_id,
    )
    await give_roles(owner_engine, org_users[("a", "viewer")], "owner")
    admin, page = await login_as("viewer"), await clients()
    assert (await login(page, asked)).json() == ASKED
    held, resume = pause_after(monkeypatch, users_repository, "set_mfa_policy")
    saving = asyncio.create_task(edit(admin, asked.user_id, mfa_policy="required"))
    await asyncio.wait_for(held.wait(), FAILSAFE_SECONDS)
    answering = asyncio.create_task(answer(page, False))
    state = await done_or_blocked(owner_engine, asked.org_id, answering)
    resume.set()
    saved, refused = await saving, await answering
    assert state == "blocked"
    assert saved.status_code == 200, saved.text
    assert refusal(refused) == INVALID
    assert await policy_of(owner_engine, asked) == ("required", False)


async def test_only_a_live_question_can_be_answered(
    clients: Any, owner_engine: AsyncEngine, new_owner: SeededUser, org_a: SeededUser
) -> None:
    """No cookie, an expired question and the challenge of another step are refused alike."""
    page = await clients()
    assert refusal(await answer(page, False)) == INVALID
    assert (await login(page, org_a)).json()["status"] == "mfa_setup"
    assert refusal(await answer(page, False)) == INVALID
    await login(page, new_owner)
    await rows(owner_engine, new_owner.org_id, "UPDATE login_challenges SET expires_at = now()")
    assert refusal(await answer(page, False)) == INVALID
    assert await policy_of(owner_engine, new_owner) == ("roles", True)


@pytest.mark.parametrize("body", [{}, {"required": "yes"}, {"required": 1}, {"required": None}])
async def test_the_answer_must_be_given(
    body: dict[str, Any], clients: Any, owner_engine: AsyncEngine, new_owner: SeededUser
) -> None:
    """Nothing is assumed, and the question stays open."""
    page = await clients()
    await login(page, new_owner)
    assert (await page.post(ROUTE, json=body)).status_code == 422
    assert await policy_of(owner_engine, new_owner) == ("roles", True)
    assert (await answer(page, False)).status_code == 200


async def test_nobody_is_asked_while_mfa_is_not_enforced(
    test_settings: Settings, clients: Any, new_owner: SeededUser
) -> None:
    """MFA_REQUIRED=false only postpones the question."""
    async with client_with(test_settings) as page:
        assert (await login(page, new_owner)).json()["status"] == "signed_in"
    strict = await clients()
    assert (await login(strict, new_owner)).json() == ASKED


async def test_an_existing_authenticator_comes_first(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Whoever has the password alone must not lift the requirement."""
    await enroll(await clients(), org_a)
    await rows(owner_engine, org_a.org_id, "UPDATE users SET mfa_choice_pending = true")
    assert (await login(await clients(), org_a)).json() == {"status": "mfa_code"}


async def test_the_question_follows_a_temporary_password(
    clients: Any, owner_engine: AsyncEngine, new_owner: SeededUser
) -> None:
    """First one's own password, then the question."""
    temporary = await make_temporary(owner_engine, new_owner)
    page = await clients()
    assert (await login(page, temporary)).json() == {"status": "new_password"}
    assert (await choose(page)).json() == ASKED
    assert (await answer(page, False)).json()["status"] == "signed_in"
