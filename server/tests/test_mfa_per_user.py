"""The MFA setting per user: what it means at sign-in, on every request and in the pages."""

from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from openflow.core.config import Settings
from openflow.core.db import session_factory_for, set_org_context
from openflow.core.mfa_policy import MfaPolicy
from openflow.repositories import users as users_repository
from tests.conftest import (
    TEST_PASSWORD,
    LoginAs,
    OrgUsers,
    SeededUser,
    TwoOrgs,
    client_with,
    load_migration,
)
from tests.conftest import set_context as set_org
from tests.mfa_helpers import audit_actions, enroll, error_code, login, rows, sign_in_with_mfa
from tests.test_mfa_account import fresh_code, turn_on
from tests.test_users import (
    BASE,
    add_custom_role,
    edit,
    give_roles,
    new_user_body,
    refusal,
    stored_state,
)
from tests.test_users_schema import INSERT_CHALLENGE, forced_tables, run_statements

MIGRATION = "0011_mfa_per_user.py"


async def set_policy(owner_engine: AsyncEngine, user: SeededUser, policy: MfaPolicy) -> None:
    """Store the user's setting and commit."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, user.org_id)
        await users_repository.set_mfa_policy(session, user.user_id, policy)


async def stored_policy(owner_engine: AsyncEngine, org_id: UUID, user_id: UUID | str) -> Any:
    """The user's setting and whether they are still to be asked."""
    found = await rows(
        owner_engine,
        org_id,
        "SELECT mfa_policy, mfa_choice_pending FROM users WHERE id = CAST(:id AS uuid)",
        id=str(user_id),
    )
    return tuple(found[0])


async def me_status(client: httpx.AsyncClient) -> int:
    """The status of the request an open page keeps sending."""
    return (await client.get("/api/auth/me")).status_code


# --- the migration ---


async def test_a_new_user_follows_the_roles(
    owner_engine: AsyncEngine, evaluator_a: SeededUser
) -> None:
    """The column defaults are what every existing user gets."""
    assert await stored_policy(owner_engine, evaluator_a.org_id, evaluator_a.user_id) == (
        "roles",
        False,
    )


async def test_an_unknown_setting_is_rejected(app_conn: AsyncConnection, two_orgs: TwoOrgs) -> None:
    """The check constraint knows the three settings only."""
    await set_org(app_conn, two_orgs.a)
    with pytest.raises(IntegrityError, match="users_mfa_policy_valid"):
        await app_conn.execute(text("UPDATE users SET mfa_policy = 'sometimes'"))


async def test_the_question_is_a_challenge_without_a_secret(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """The purpose "mfa_choice" can be stored."""
    await set_org(app_conn, two_orgs.a)
    await app_conn.execute(text("DELETE FROM login_challenges"))
    params = {"org": two_orgs.a, "user": two_orgs.user_a, "purpose": "mfa_choice"}
    await app_conn.execute(INSERT_CHALLENGE, params)


async def test_downgrade_and_upgrade_with_an_open_question(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An open question would break the older check, so the downgrade removes it first."""
    migration = load_migration(MIGRATION)
    await set_org(owner_conn, two_orgs.b)
    await owner_conn.execute(text("UPDATE login_challenges SET purpose = 'mfa_choice'"))
    executed: list[str] = []
    monkeypatch.setattr(migration, "op", type("Op", (), {"execute": staticmethod(executed.append)}))
    # The transaction is rolled back after the test, so the schema of the run stays.
    for step in (migration.downgrade, migration.upgrade):
        executed.clear()
        step()
        await run_statements(owner_conn, executed)
    assert await forced_tables(owner_conn, "login_challenges") == {"login_challenges"}
    await set_org(owner_conn, two_orgs.b)
    left = await owner_conn.execute(text("SELECT count(*) FROM login_challenges"))
    assert left.scalar_one() == 0


# --- signing in, and an open page ---


async def test_required_applies_to_the_next_request(
    clients: Any, owner_engine: AsyncEngine, evaluator_a: SeededUser
) -> None:
    """A session opened with the password alone ends, and signing in leads to the setup."""
    page = await clients()
    assert (await login(page, evaluator_a)).json()["status"] == "signed_in"
    assert await me_status(page) == 200
    await set_policy(owner_engine, evaluator_a, "required")
    refused = await page.get("/api/auth/me")
    assert (refused.status_code, error_code(refused)) == (401, "auth.not_authenticated")
    assert (await login(page, evaluator_a)).json()["status"] == "mfa_setup"


async def test_required_keeps_a_session_that_showed_a_code(
    clients: Any, owner_engine: AsyncEngine, evaluator_a: SeededUser
) -> None:
    """Someone who already uses an authenticator is not disturbed."""
    page = await clients()
    assert (await login(page, evaluator_a)).json()["status"] == "signed_in"
    await turn_on(page)
    await set_policy(owner_engine, evaluator_a, "required")
    assert await me_status(page) == 200


async def test_not_required_lets_an_owner_in_with_a_password(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """The setting wins over privileged roles, at sign-in and on the next request."""
    await set_policy(owner_engine, org_a, "not_required")
    page = await clients()
    assert (await login(page, org_a)).json()["status"] == "signed_in"
    assert await me_status(page) == 200


async def test_not_required_still_asks_for_an_existing_authenticator(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """The authenticator stays until its user turns it off."""
    page = await clients()
    await enroll(page, org_a)
    await set_policy(owner_engine, org_a, "not_required")
    assert (await login(page, org_a)).json() == {"status": "mfa_code"}


async def test_the_installation_can_turn_every_requirement_off(
    test_settings: Settings, owner_engine: AsyncEngine, evaluator_a: SeededUser
) -> None:
    """With MFA_REQUIRED=false even "required" asks for nothing."""
    await set_policy(owner_engine, evaluator_a, "required")
    async with client_with(test_settings) as page:
        assert (await login(page, evaluator_a)).json()["status"] == "signed_in"
        assert await me_status(page) == 200
        assert (await page.get("/api/auth/mfa")).json()["required"] is False


# --- the account page ---


async def test_a_required_user_cannot_turn_mfa_off(
    clients: Any, owner_engine: AsyncEngine, evaluator_a: SeededUser
) -> None:
    """The account page follows the setting, whatever the roles are."""
    page = await clients()
    await login(page, evaluator_a)
    secret, _ = await turn_on(page)
    assert (await page.get("/api/auth/mfa")).json()["required"] is False
    await set_policy(owner_engine, evaluator_a, "required")
    assert (await page.get("/api/auth/mfa")).json()["required"] is True
    body = {"password": TEST_PASSWORD, "code": await fresh_code(owner_engine, evaluator_a, secret)}
    refused = await page.post("/api/auth/mfa/disable", json=body)
    assert (refused.status_code, error_code(refused)) == (409, "auth.mfa_required")


async def test_an_owner_who_need_not_use_mfa_turns_it_off(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Afterwards the password alone is enough."""
    page = await clients()
    secret, _ = await sign_in_with_mfa(page, org_a)
    await set_policy(owner_engine, org_a, "not_required")
    body = {"password": TEST_PASSWORD, "code": await fresh_code(owner_engine, org_a, secret)}
    assert (await page.post("/api/auth/mfa/disable", json=body)).status_code == 204
    assert await me_status(page) == 200


# --- the users list ---


async def test_the_list_follows_the_setting(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser, evaluator_a: SeededUser
) -> None:
    """Required without an authenticator is told apart from not required."""
    await set_policy(owner_engine, org_a, "not_required")
    await set_policy(owner_engine, evaluator_a, "required")
    page = await clients()
    await login(page, org_a)
    listed = {user["username"]: user["mfa"] for user in (await page.get("/api/users")).json()}
    assert listed == {org_a.username: "off", evaluator_a.username: "required"}


# --- choosing the setting when creating and editing ---


@pytest.mark.parametrize(
    ("body", "expected"),
    [({}, "roles"), ({"mfa_policy": "required"}, "required")],
)
async def test_creating_stores_the_setting(
    body: dict[str, str], expected: str, login_as: LoginAs, owner_engine: AsyncEngine
) -> None:
    """Left out, the roles decide; the answer and the audit row show the setting."""
    admin = await login_as("hr_admin")
    response = await admin.post(BASE, json=new_user_body(**body))
    assert response.status_code == 201, response.text
    user = response.json()["user"]
    assert user["mfa_policy"] == expected
    org_id = (await admin.get("/api/auth/me")).json()["org"]["id"]
    assert await stored_policy(owner_engine, UUID(org_id), user["id"]) == (expected, False)
    [audited] = await audit_actions(owner_engine, UUID(org_id), "user.created")
    assert (audited.data["mfa_policy_before"], audited.data["mfa_policy_after"]) == (None, expected)
    assert "mfa_policy" in audited.data["changed"]


@pytest.mark.parametrize(
    ("policy", "status"), [("roles", 201), ("required", 403), ("not_required", 403)]
)
async def test_an_inviter_leaves_the_setting_to_the_roles(
    policy: str,
    status: int,
    login_as: LoginAs,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """Deciding it needs role.manage besides user.invite."""
    inviter = org_users[("a", "viewer")]
    grants = {"user.view": "all", "user.invite": "all", "job.view": "all"}
    await add_custom_role(owner_engine, inviter.org_id, "inviter", grants)
    await add_custom_role(owner_engine, inviter.org_id, "plain", {"job.view": "own"})
    await give_roles(owner_engine, inviter, "inviter")
    client = await login_as("viewer")
    before = await stored_state(owner_engine, inviter.org_id)
    response = await client.post(BASE, json=new_user_body(role_keys=["plain"], mfa_policy=policy))
    assert response.status_code == status, response.text
    if status == 403:
        assert error_code(response) == "authz.missing_permission"
        assert response.json()["error"]["details"] == {"permission": "role.manage"}
        assert await stored_state(owner_engine, inviter.org_id) == before


async def test_editing_changes_the_setting(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """The answer shows it, and the audit row holds both values."""
    target = org_users[("a", "recruiter")]
    response = await edit(await login_as("hr_admin"), target.user_id, mfa_policy="not_required")
    assert response.status_code == 200, response.text
    assert response.json()["mfa_policy"] == "not_required"
    assert (await stored_policy(owner_engine, target.org_id, target.user_id))[0] == "not_required"
    [audited] = await audit_actions(owner_engine, target.org_id, "user.updated")
    assert audited.data == {
        "roles_before": ["recruiter"],
        "roles_after": ["recruiter"],
        "mfa_policy_before": "roles",
        "mfa_policy_after": "not_required",
        "changed": ["mfa_policy"],
    }


@pytest.mark.parametrize(
    ("admin", "target", "changes", "expected"),
    [
        # Another admin changed it since the form was opened.
        (
            "hr_admin",
            "recruiter",
            {"mfa_policy": "required", "expected_mfa_policy": "required"},
            (409, "user.changed"),
        ),
        ("hr_admin", "hr_admin", {"mfa_policy": "not_required"}, (409, "user.own_account")),
        ("owner", "owner", {"mfa_policy": "required"}, (409, "user.own_account")),
        ("hr_admin", "owner", {"mfa_policy": "not_required"}, (403, "user.not_manageable")),
        ("hr_admin", "recruiter", {"mfa_policy": "sometimes"}, (422, "request.validation_error")),
        ("recruiter", "viewer", {"mfa_policy": "required"}, (403, "authz.missing_permission")),
    ],
)
async def test_a_refused_setting_changes_nothing(
    admin: str,
    target: str,
    changes: dict[str, str],
    expected: tuple[int, str],
    login_as: LoginAs,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """Stale, one's own, beyond one's privileges, unknown or without the permission."""
    user = org_users[("a", target)]
    client = await login_as(admin)
    before = await stored_state(owner_engine, user.org_id)
    body = {
        "username": user.username,
        "display_name": "Seeded",
        "email": None,
        "role_keys": [target],
        "expected_role_keys": [target],
        "mfa_policy": "roles",
        "expected_mfa_policy": "roles",
        "password": TEST_PASSWORD,
    }
    response = await client.put(f"{BASE}/{user.user_id}", json=body | changes)
    assert refusal(response) == expected
    assert await stored_state(owner_engine, user.org_id) == before


async def test_an_edit_says_which_setting_it_saw(login_as: LoginAs, org_users: OrgUsers) -> None:
    """Without both fields an old page could overwrite a setting that it does not know."""
    target = org_users[("a", "recruiter")]
    body = new_user_body(username=target.username, expected_role_keys=["recruiter"])
    response = await (await login_as("hr_admin")).put(f"{BASE}/{target.user_id}", json=body)
    assert response.status_code == 422
    missing = {entry["loc"][-1] for entry in response.json()["error"]["details"]["errors"]}
    assert missing == {"mfa_policy", "expected_mfa_policy"}


async def test_only_a_changed_setting_answers_the_first_owners_question(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """Another owner who only corrects a name leaves the question open."""
    asked = org_users[("a", "owner")]
    await rows(
        owner_engine,
        asked.org_id,
        "UPDATE users SET mfa_choice_pending = true WHERE id = :id",
        id=asked.user_id,
    )
    await give_roles(owner_engine, org_users[("a", "viewer")], "owner")
    other = await login_as("viewer")
    assert (await edit(other, asked.user_id, display_name="Ada")).status_code == 200
    assert await stored_policy(owner_engine, asked.org_id, asked.user_id) == ("roles", True)
    assert (await edit(other, asked.user_id, mfa_policy="required")).status_code == 200
    assert await stored_policy(owner_engine, asked.org_id, asked.user_id) == ("required", False)


async def test_the_form_knows_whether_mfa_is_enforced(clients: Any, org_a: SeededUser) -> None:
    """mfa_enforced is the setting of the installation."""
    page = await clients()
    await sign_in_with_mfa(page, org_a)
    assert (await page.get(f"{BASE}/form-options")).json()["mfa_enforced"] is True
