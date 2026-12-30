"""The users routes: who sees the list, who may change whom, and what is recorded."""

import asyncio
import json
import re
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import structlog.testing
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from openflow.core.authz import covers
from openflow.core.db import session_factory_for, set_org_context
from openflow.core.permissions import REGISTRY, Scope
from openflow.repositories import login_challenges as challenges_repository
from openflow.repositories import orgs as orgs_repository
from openflow.repositories import roles as roles_repository
from openflow.repositories import sessions as sessions_repository
from openflow.repositories import users as users_repository
from openflow.services import user_changes
from openflow.services.roles import PRESET_ROLES, permission_catalog
from tests.concurrency_helpers import FAILSAFE_SECONDS, done_or_blocked, pause_after
from tests.conftest import (
    PRESET_ROLE_KEYS,
    TEST_PASSWORD,
    LoginAs,
    OrgUsers,
    SeededUser,
)
from tests.mfa_helpers import (
    audit_actions,
    code_for,
    enroll,
    error_code,
    login,
    post_code,
    rows,
    sign_in_with_mfa,
    user_rows,
)
from tests.test_mfa_account import unused_code_hashes
from tests.test_temporary_password import choose, make_temporary

BASE = "/api/users"
ACTIONS = ("temporary-password", "reset-mfa", "deactivate", "reactivate")
ACTION_AUDITS = (
    "user.temporary_password_set",
    "auth.mfa_reset",
    "user.deactivated",
    "user.reactivated",
)


async def add_custom_role(
    owner_engine: AsyncEngine, org_id: UUID, key: str, grants: dict[str, str]
) -> None:
    """Add a role of the organization's own with the given grants."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_id)
        role_id = await roles_repository.insert_role(
            session, org_id=org_id, key=key, name=key, preset_key=None, is_locked=False
        )
        await roles_repository.insert_grants(session, org_id=org_id, role_id=role_id, grants=grants)


async def set_roles(session: AsyncSession, user: SeededUser, *role_keys: str) -> None:
    """Replace the user's roles inside the caller's transaction."""
    await set_org_context(session, user.org_id)
    await session.execute(
        text("DELETE FROM user_roles WHERE user_id = :user_id"), {"user_id": user.user_id}
    )
    await session.execute(
        text(
            "INSERT INTO user_roles (user_id, role_id, org_id) "
            "SELECT :user_id, id, org_id FROM roles WHERE org_id = :org_id AND key = ANY(:keys)"
        ),
        {"user_id": user.user_id, "org_id": user.org_id, "keys": list(role_keys)},
    )


async def give_roles(owner_engine: AsyncEngine, user: SeededUser, *role_keys: str) -> None:
    """Replace the user's roles and commit."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_roles(session, user, *role_keys)


async def stored_state(owner_engine: AsyncEngine, org_id: UUID) -> Any:
    """Everything a users route may write in the organization."""
    users = await rows(
        owner_engine,
        org_id,
        "SELECT u.id, u.username, u.display_name, u.email, u.password_hash, "
        "u.password_expires_at, u.is_active, u.mfa_policy, u.mfa_choice_pending, "
        "ARRAY(SELECT r.key FROM user_roles ur JOIN roles r ON r.id = ur.role_id "
        "WHERE ur.user_id = u.id ORDER BY r.key) AS roles FROM users u ORDER BY u.id",
    )
    signed_in = await rows(owner_engine, org_id, "SELECT token_hash FROM sessions ORDER BY 1")
    waiting = await rows(owner_engine, org_id, "SELECT token_hash FROM login_challenges ORDER BY 1")
    audited = await audit_actions(
        owner_engine, org_id, "user.created", "user.updated", *ACTION_AUDITS
    )
    return users, signed_in, waiting, audited


def new_user_body(**changes: Any) -> dict[str, Any]:
    """A valid creation request by an admin who signed in with the test password."""
    body = {
        "username": "new.user",
        "display_name": "New User",
        "email": "new@x.test",
        "role_keys": ["recruiter"],
        "password": TEST_PASSWORD,
    }
    return body | changes


async def listed(client: httpx.AsyncClient) -> dict[str, dict[str, Any]]:
    """The user list keyed by username."""
    response = await client.get(BASE)
    assert response.status_code == 200, response.text
    return {user["username"]: user for user in response.json()}


async def edit(client: httpx.AsyncClient, user_id: UUID | str, **changes: Any) -> httpx.Response:
    """PUT the user as currently listed, with the changes applied."""
    current = next(u for u in (await listed(client)).values() if u["id"] == str(user_id))
    body = {
        "username": current["username"],
        "display_name": current["display_name"],
        "email": current["email"],
        "role_keys": current["role_keys"],
        "expected_role_keys": current["role_keys"],
        "mfa_policy": current["mfa_policy"],
        "expected_mfa_policy": current["mfa_policy"],
        "password": TEST_PASSWORD,
    }
    return await client.put(f"{BASE}/{user_id}", json=body | changes)


def edit_body(username: str, role_keys: list[str], **changes: Any) -> dict[str, Any]:
    """An edit request that does not depend on the list."""
    body = {
        "username": username,
        "display_name": "Seeded",
        "email": None,
        "role_keys": role_keys,
        "expected_role_keys": role_keys,
        "mfa_policy": "roles",
        "expected_mfa_policy": "roles",
        "password": TEST_PASSWORD,
    }
    return body | changes


def refusal(response: httpx.Response) -> tuple[int, str]:
    """Status and code of an error answer."""
    return response.status_code, error_code(response)


# --- the comparison ---


@pytest.mark.parametrize(
    ("holder", "grants", "expected"),
    [
        ({}, {}, True),
        ({"job.view": "all"}, {"job.view": "own"}, True),
        ({"job.view": "assigned"}, {"job.view": "assigned"}, True),
        ({"job.view": "assigned"}, {"job.view": "all"}, False),
        ({"job.view": "own"}, {"job.view": "assigned"}, False),
        ({"job.view": "all"}, {"job.view": "all", "job.edit": "own"}, False),
    ],
)
def test_covers_compares_every_grant_with_its_scope(
    holder: dict[str, Scope], grants: dict[str, Scope], expected: bool
) -> None:
    """own < assigned < all, and a missing key is never covered."""
    assert covers(holder, grants) is expected


# --- the list and the form options ---


@pytest.mark.parametrize("role", ["recruiter", "viewer"])
@pytest.mark.parametrize("path", [BASE, f"{BASE}/form-options"])
async def test_list_needs_user_view(role: str, path: str, login_as: LoginAs) -> None:
    """Without user.view there is no list and no form."""
    response = await (await login_as(role)).get(path)
    assert refusal(response) == (403, "authz.missing_permission")
    assert response.headers["cache-control"] == "no-store"


async def test_list_shows_every_user_of_the_organization_only(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """Inactive users are listed, other organizations' are not; sorted by display name."""
    org_id = org_users[("a", "owner")].org_id
    names = dict(zip(PRESET_ROLE_KEYS, ("frank", "Eve", "dora", "Carl", "bob", "Ann"), strict=True))
    for role_key, name in names.items():
        await rows(
            owner_engine,
            org_id,
            "UPDATE users SET display_name = :name, is_active = :active WHERE id = :user_id",
            name=name,
            active=role_key != "viewer",
            user_id=org_users[("a", role_key)].user_id,
        )
    client = await login_as("hr_admin")
    response = await client.get(BASE)
    assert response.headers["cache-control"] == "no-store"
    users = response.json()
    assert [u["display_name"] for u in users] == ["Ann", "bob", "Carl", "dora", "Eve", "frank"]
    assert {u["id"] for u in users} == {
        str(org_users[("a", role_key)].user_id) for role_key in PRESET_ROLE_KEYS
    }
    viewer = users[0]
    assert viewer == {
        "id": str(org_users[("a", "viewer")].user_id),
        "username": "viewer@a.test",
        "display_name": "Ann",
        "email": None,
        "role_keys": ["viewer"],
        "grants": dict(PRESET_ROLES["viewer"].grants),
        "is_active": False,
        "password_expires_at": None,
        "mfa": "off",
        "mfa_policy": "roles",
        "is_self": False,
        "can_manage": True,
    }
    assert "argon2" not in response.text and "password_hash" not in response.text


async def test_list_says_whom_the_caller_may_manage(login_as: LoginAs) -> None:
    """Not an Owner for an HR Admin, and never oneself."""
    users = await listed(await login_as("hr_admin"))
    assert [name for name, u in users.items() if u["is_self"]] == ["hr_admin@a.test"]
    assert {name for name, u in users.items() if not u["can_manage"]} == {
        "a@x.test",
        "hr_admin@a.test",
    }


@pytest.mark.parametrize(
    ("permission", "manages"),
    [("user.view", False), ("role.manage", True), ("user.deactivate", True)],
)
async def test_can_manage_needs_a_permission_that_changes_users(
    permission: str,
    manages: bool,
    login_as: LoginAs,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """Seeing users alone manages nobody; the comparison then decides whom."""
    admin = org_users[("a", "viewer")]
    grants = dict.fromkeys(("user.view", permission), "all")
    await add_custom_role(owner_engine, admin.org_id, "custom", grants)
    await add_custom_role(owner_engine, admin.org_id, "plain", {"user.view": "own"})
    await give_roles(owner_engine, admin, "custom")
    await give_roles(owner_engine, org_users[("a", "evaluator")], "plain")
    users = await listed(await login_as("viewer"))
    assert users["evaluator@a.test"]["can_manage"] is manages
    assert users["recruiter@a.test"]["can_manage"] is False


async def test_list_says_who_has_mfa(
    clients: Any, org_a: SeededUser, hr_admin_a: SeededUser, evaluator_a: SeededUser
) -> None:
    """on with an authenticator, required when the role needs one and none is set up, else off."""
    client = await clients()
    await sign_in_with_mfa(client, org_a)
    users = await listed(client)
    assert {name: u["mfa"] for name, u in users.items()} == {
        org_a.username: "on",
        hr_admin_a.username: "required",
        evaluator_a.username: "off",
    }


async def test_nobody_is_required_to_use_mfa_while_the_setting_is_off(login_as: LoginAs) -> None:
    """MFA_REQUIRED=false turns the requirement off in the list too."""
    users = await listed(await login_as("owner"))
    assert {u["mfa"] for u in users.values()} == {"off"}


async def test_form_options(login_as: LoginAs) -> None:
    """Every role of the organization, whether the caller may hand it out, and the areas."""
    response = await (await login_as("hr_admin")).get(f"{BASE}/form-options")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    options = response.json()
    assert {r["key"]: r["assignable"] for r in options["roles"]} == {
        key: key != "owner" for key in PRESET_ROLE_KEYS
    }
    hr_admin = next(r for r in options["roles"] if r["key"] == "hr_admin")
    assert hr_admin == {
        "key": "hr_admin",
        "name": "HR Admin",
        "grants": dict(PRESET_ROLES["hr_admin"].grants),
        "assignable": True,
        "requires_mfa": True,
    }
    assert {r["key"] for r in options["roles"] if r["requires_mfa"]} == {
        "owner",
        "hr_admin",
        "recruiter",
    }
    assert options["mfa_enforced"] is False
    assert options["areas"] == [area.model_dump() for area in permission_catalog()]


# --- creating ---


async def test_create_a_recruiter(
    login_as: LoginAs, client: httpx.AsyncClient, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """The answer carries the temporary password once; it leads to choosing an own one."""
    org_id = org_users[("a", "owner")].org_id
    admin = await login_as("hr_admin")
    with structlog.testing.capture_logs() as events:
        response = await admin.post(BASE, json=new_user_body(username=" new.user "))
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    temporary = response.json()["temporary_password"]
    assert re.fullmatch(r"[a-z]+-[a-z]+-[1-9][0-9]", temporary)
    created = response.json()["user"]
    assert created == (await listed(admin))["new.user"]
    assert (created["display_name"], created["email"]) == ("New User", "new@x.test")
    assert created["role_keys"] == ["recruiter"]
    assert created["can_manage"] is True and created["password_expires_at"] is not None
    stored = await rows(
        owner_engine,
        org_id,
        "SELECT password_hash, password_expires_at - now() AS remaining "
        "FROM users WHERE username = 'new.user'",
    )
    assert stored[0].password_hash.startswith("$argon2id$")
    assert 6.99 < stored[0].remaining.total_seconds() / 86400 <= 7

    signed_in = await login(client, SeededUser(org_id, UUID(created["id"]), "new.user", temporary))
    assert signed_in.json() == {"status": "new_password"}

    audited = await rows(
        owner_engine,
        org_id,
        "SELECT actor_id, entity_type, entity_id, data FROM audit_log "
        "WHERE action = 'user.created'",
    )
    assert [tuple(row) for row in audited] == [
        (
            org_users[("a", "hr_admin")].user_id,
            "user",
            UUID(created["id"]),
            {
                "roles_before": [],
                "roles_after": ["recruiter"],
                "mfa_policy_before": None,
                "mfa_policy_after": "roles",
                "changed": ["display_name", "email", "mfa_policy", "role_keys", "username"],
            },
        )
    ]
    trail = str(events) + json.dumps([row.data for row in audited])
    for secret in (temporary, TEST_PASSWORD, "new@x.test"):
        assert secret not in trail


@pytest.mark.parametrize(
    ("sent", "stored"), [("  a@b.test ", "a@b.test"), ("   ", None), (None, None)]
)
async def test_email_is_stripped_and_optional(
    sent: str | None, stored: str | None, login_as: LoginAs
) -> None:
    """An empty address is no address."""
    response = await (await login_as("hr_admin")).post(BASE, json=new_user_body(email=sent))
    assert response.status_code == 201, response.text
    assert response.json()["user"]["email"] == stored


async def test_duplicate_role_keys_count_once(login_as: LoginAs) -> None:
    """The same key twice is one role."""
    body = new_user_body(role_keys=["viewer", "recruiter", "viewer"])
    response = await (await login_as("hr_admin")).post(BASE, json=body)
    assert response.status_code == 201, response.text
    assert response.json()["user"]["role_keys"] == ["recruiter", "viewer"]


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"role_keys": ["owner"]}, (403, "user.role_not_assignable")),
        ({"role_keys": ["recruiter", "owner"]}, (403, "user.role_not_assignable")),
        ({"role_keys": ["no_such_role"]}, (403, "user.role_not_assignable")),
        ({"role_keys": ["only_in_b"]}, (403, "user.role_not_assignable")),
        ({"role_keys": ["<role id of b>"]}, (403, "user.role_not_assignable")),
        ({"role_keys": []}, (422, "user.role_required")),
        ({"display_name": "   "}, (422, "user.invalid_name")),
        ({"display_name": "a\x00b"}, (422, "user.invalid_name")),
        ({"username": "no spaces"}, (422, "user.invalid_username")),
        ({"email": "no-at-sign"}, (422, "user.invalid_email")),
        ({"email": "a\x00@x.test"}, (422, "user.invalid_email")),
        ({"username": "B@X.test"}, (409, "user.username_taken")),
    ],
)
async def test_refused_creation_stores_nothing(
    changes: dict[str, Any],
    expected: tuple[int, str],
    login_as: LoginAs,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """Each rule has its own error; a username is taken across organizations."""
    org_a, org_b = org_users[("a", "owner")], org_users[("b", "owner")]
    await add_custom_role(owner_engine, org_b.org_id, "only_in_b", {"job.view": "own"})
    if changes.get("role_keys") == ["<role id of b>"]:
        found = await rows(
            owner_engine,
            org_b.org_id,
            "SELECT id FROM roles WHERE key = 'viewer' AND org_id = :o",
            o=org_b.org_id,
        )
        changes = {"role_keys": [str(found[0].id)]}
    admin = await login_as("hr_admin")
    before = await stored_state(owner_engine, org_a.org_id)
    response = await admin.post(BASE, json=new_user_body(**changes))
    assert refusal(response) == expected, response.text
    assert response.headers["cache-control"] == "no-store"
    assert await stored_state(owner_engine, org_a.org_id) == before


@pytest.mark.parametrize(
    ("role_key", "status"),
    [
        ("same", 201),
        ("narrower", 201),
        ("wider", 403),
        ("more", 403),
        ("viewer", 403),
    ],
)
async def test_an_inviter_hands_out_only_their_own_privileges(
    role_key: str, status: int, login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """Scope included: assigned does not cover all."""
    admin = org_users[("a", "viewer")]
    held = {"user.view": "all", "user.invite": "all", "job.view": "assigned"}
    offered = {
        "inviter": held,
        "same": {"job.view": "assigned"},
        "narrower": {"job.view": "own"},
        "wider": {"job.view": "all"},
        "more": {"job.view": "own", "job.edit": "own"},
    }
    for key, grants in offered.items():
        await add_custom_role(owner_engine, admin.org_id, key, grants)
    await give_roles(owner_engine, admin, "inviter")
    client = await login_as("viewer")
    response = await client.post(BASE, json=new_user_body(role_keys=[role_key]))
    assert response.status_code == status, response.text
    if status == 403:
        assert error_code(response) == "user.role_not_assignable"


@pytest.mark.parametrize("method", ["post", "put"])
async def test_changes_need_their_permission(
    method: str, login_as: LoginAs, org_users: OrgUsers
) -> None:
    """Recruiters neither create nor edit."""
    client = await login_as("recruiter")
    if method == "post":
        response = await client.post(BASE, json=new_user_body())
    else:
        target = org_users[("a", "viewer")]
        response = await client.put(
            f"{BASE}/{target.user_id}", json=edit_body(target.username, ["viewer"])
        )
    assert refusal(response) == (403, "authz.missing_permission")


async def test_wrong_admin_password_stores_nothing_and_is_limited(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """The sign-in limits apply: five wrong tries, then not even the right one."""
    org_id = org_users[("a", "owner")].org_id
    admin = await login_as("hr_admin")
    before = await stored_state(owner_engine, org_id)
    for _ in range(5):
        wrong = await admin.post(BASE, json=new_user_body(password="wrong password"))
        assert refusal(wrong) == (401, "auth.invalid_credentials")
        assert wrong.headers["cache-control"] == "no-store"
    blocked = await admin.post(BASE, json=new_user_body())
    assert refusal(blocked) == (429, "auth.too_many_attempts")
    assert int(blocked.headers["Retry-After"]) > 0
    assert await stored_state(owner_engine, org_id) == before


def record_hashing(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Note each temporary password hash and each organization lock, in order."""
    events: list[str] = []
    real_hash, real_lock = user_changes.hash_password, orgs_repository.lock_org

    def hashing(password: str) -> str:
        """Note the hash, then make it."""
        events.append("hash")
        return real_hash(password)

    async def locking(session: AsyncSession, org_id: UUID) -> None:
        """Note the lock, then take it."""
        events.append("lock")
        await real_lock(session, org_id)

    monkeypatch.setattr(user_changes, "hash_password", hashing)
    monkeypatch.setattr(orgs_repository, "lock_org", locking)
    return events


async def make_temporary_password(
    change: str, client: httpx.AsyncClient, target: SeededUser, password: str = TEST_PASSWORD
) -> httpx.Response:
    """Do one of the two changes that hand out a temporary password."""
    if change == "create":
        return await client.post(BASE, json=new_user_body(password=password))
    return await act(client, target.user_id, "temporary-password", password)


@pytest.mark.parametrize("change", ["create", "reset"])
async def test_a_refused_admin_password_costs_no_hash(
    change: str, login_as: LoginAs, monkeypatch: pytest.MonkeyPatch, org_users: OrgUsers
) -> None:
    """Neither a wrong password nor a reached limit pays for the slow hash."""
    target = org_users[("a", "recruiter")]
    admin = await login_as("hr_admin")
    events = record_hashing(monkeypatch)
    for _ in range(5):
        wrong = await make_temporary_password(change, admin, target, "wrong password")
        assert refusal(wrong) == (401, "auth.invalid_credentials")
    blocked = await make_temporary_password(change, admin, target)
    assert refusal(blocked) == (429, "auth.too_many_attempts")
    assert events == []


@pytest.mark.parametrize("change", ["create", "reset"])
async def test_the_temporary_password_is_hashed_before_the_organization_is_locked(
    change: str, login_as: LoginAs, monkeypatch: pytest.MonkeyPatch, org_users: OrgUsers
) -> None:
    """Hashing is slow, so no other change waits for it."""
    target = org_users[("a", "recruiter")]
    admin = await login_as("hr_admin")
    events = record_hashing(monkeypatch)
    response = await make_temporary_password(change, admin, target)
    assert response.status_code in (200, 201), response.text
    assert events == ["hash", "lock"]


# --- editing ---


async def test_changed_roles_apply_to_the_next_request(
    login_as: LoginAs, org_users: OrgUsers
) -> None:
    """The user's open session gets the new grants at once."""
    admin, user = await login_as("hr_admin"), await login_as("evaluator")
    assert (await user.get(BASE)).status_code == 403
    target = org_users[("a", "evaluator")]
    response = await edit(admin, target.user_id, role_keys=["hr_admin"])
    assert response.status_code == 200, response.text
    assert response.json()["role_keys"] == ["hr_admin"]
    assert response.headers["cache-control"] == "no-store"
    assert (await user.get(BASE)).status_code == 200


async def test_edit_records_roles_and_changed_fields(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """Profile and roles are stored; the audit row names the fields, never the address."""
    target = org_users[("a", "evaluator")]
    admin = await login_as("hr_admin")
    response = await edit(
        admin,
        target.user_id,
        username=" renamed ",
        display_name=" Renamed ",
        email="private@x.test",
        role_keys=["viewer", "recruiter"],
    )
    assert response.status_code == 200, response.text
    assert response.json() == (await listed(admin))["renamed"]
    assert response.json()["display_name"] == "Renamed"
    assert response.json()["email"] == "private@x.test"
    assert response.json()["role_keys"] == ["recruiter", "viewer"]
    audited = await audit_actions(owner_engine, target.org_id, "user.updated")
    assert [row.data for row in audited] == [
        {
            "roles_before": ["evaluator"],
            "roles_after": ["recruiter", "viewer"],
            "mfa_policy_before": "roles",
            "mfa_policy_after": "roles",
            "changed": ["display_name", "email", "role_keys", "username"],
        }
    ]
    assert "private@x.test" not in audited[0].data_text
    assert TEST_PASSWORD not in audited[0].data_text


async def test_hr_admin_cannot_edit_an_owner(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """Even to take privileges away, with roles the HR Admin could hand out."""
    owner = org_users[("a", "owner")]
    admin = await login_as("hr_admin")
    before = await stored_state(owner_engine, owner.org_id)
    response = await edit(admin, owner.user_id, role_keys=["viewer"])
    assert refusal(response) == (403, "user.not_manageable")
    assert await stored_state(owner_engine, owner.org_id) == before


async def test_hr_admin_cannot_promote_to_owner(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """A request the page never offers."""
    target = org_users[("a", "recruiter")]
    admin = await login_as("hr_admin")
    before = await stored_state(owner_engine, target.org_id)
    response = await edit(admin, target.user_id, role_keys=["owner"])
    assert refusal(response) == (403, "user.role_not_assignable")
    assert await stored_state(owner_engine, target.org_id) == before


async def test_nobody_changes_their_own_roles(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """Not even within their own privileges; name, username and email may change."""
    own = org_users[("a", "hr_admin")]
    admin = await login_as("hr_admin")
    before = await stored_state(owner_engine, own.org_id)
    refused = await edit(admin, own.user_id, role_keys=["hr_admin", "viewer"])
    assert refusal(refused) == (409, "user.own_account")
    assert await stored_state(owner_engine, own.org_id) == before
    allowed = await edit(
        admin, own.user_id, username="hr.boss", display_name="Boss", email="boss@x.test"
    )
    assert allowed.status_code == 200, allowed.text
    assert (allowed.json()["is_self"], allowed.json()["can_manage"]) == (True, False)
    assert allowed.json()["username"] == "hr.boss"
    assert (await admin.get(BASE)).status_code == 200


async def test_a_stale_form_changes_nothing(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """The roles changed since the form was opened."""
    target = org_users[("a", "recruiter")]
    admin = await login_as("hr_admin")
    before = await stored_state(owner_engine, target.org_id)
    response = await edit(
        admin,
        target.user_id,
        display_name="Stale",
        role_keys=["recruiter", "viewer"],
        expected_role_keys=["recruiter", "viewer"],
    )
    assert refusal(response) == (409, "user.changed")
    assert await stored_state(owner_engine, target.org_id) == before


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"role_keys": []}, (422, "user.role_required")),
        ({"display_name": " "}, (422, "user.invalid_name")),
        ({"username": "x"}, (422, "user.invalid_username")),
        ({"email": "nope"}, (422, "user.invalid_email")),
        ({"username": "b@x.test"}, (409, "user.username_taken")),
        ({"role_keys": ["no_such_role"]}, (403, "user.role_not_assignable")),
        ({"password": "wrong password"}, (401, "auth.invalid_credentials")),
    ],
)
async def test_refused_edit_stores_nothing(
    changes: dict[str, Any],
    expected: tuple[int, str],
    login_as: LoginAs,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """The creation rules hold for edits too."""
    target = org_users[("a", "recruiter")]
    admin = await login_as("hr_admin")
    before = await stored_state(owner_engine, target.org_id)
    response = await edit(admin, target.user_id, **changes)
    assert refusal(response) == expected, response.text
    assert await stored_state(owner_engine, target.org_id) == before


@pytest.mark.parametrize("whom", ["other_organization", "nobody"])
async def test_users_of_other_organizations_are_not_found(
    whom: str, login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """Answered like a user who does not exist."""
    other = org_users[("b", "viewer")]
    user_id = other.user_id if whom == "other_organization" else uuid4()
    admin = await login_as("owner")
    before = await stored_state(owner_engine, other.org_id)
    response = await admin.put(f"{BASE}/{user_id}", json=edit_body("taken.over", ["viewer"]))
    assert refusal(response) == (404, "resource.not_found")
    assert await stored_state(owner_engine, other.org_id) == before


async def add_full_admins(owner_engine: AsyncEngine, org_id: UUID, *admins: SeededUser) -> None:
    """Give users every privilege through a role that is not the Owner role."""
    await add_custom_role(owner_engine, org_id, "everything", dict.fromkeys(REGISTRY, "all"))
    for admin in admins:
        await give_roles(owner_engine, admin, "everything")


async def test_the_last_owner_keeps_the_role(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """Removing it is refused as a whole, the name change with it."""
    owner = org_users[("a", "owner")]
    await add_full_admins(owner_engine, owner.org_id, org_users[("a", "viewer")])
    admin = await login_as("viewer")
    before = await stored_state(owner_engine, owner.org_id)
    response = await edit(admin, owner.user_id, display_name="Gone", role_keys=["viewer"])
    assert refusal(response) == (409, "role.last_owner")
    assert await stored_state(owner_engine, owner.org_id) == before


@pytest.mark.parametrize("path", [BASE, f"{BASE}/", f"{BASE}/{uuid4()}", f"{BASE}/a/b"])
async def test_everything_below_users_is_not_cached(path: str, client: httpx.AsyncClient) -> None:
    """Anonymous callers, unknown routes and wrong methods included."""
    for method in ("GET", "POST", "PUT", "DELETE"):
        response = await client.request(method, path)
        assert response.headers.get("cache-control") == "no-store", (method, response.text)


@pytest.mark.parametrize("path", ["/api/users-export", "/api/usersx/1", "/api/user"])
async def test_look_alike_paths_are_left_alone(path: str, client: httpx.AsyncClient) -> None:
    """The prefix ends at a slash."""
    assert "cache-control" not in (await client.get(path)).headers


# --- locks ---


async def hold_organization(session: AsyncSession, org_id: UUID) -> None:
    """Take the lock every change to a user starts with."""
    await set_org_context(session, org_id)
    # Spelled out, so the test still holds the lock if the repository stops taking it.
    await session.execute(
        text("SELECT 1 FROM orgs WHERE id = :org_id FOR NO KEY UPDATE"), {"org_id": org_id}
    )


async def deactivate(session: AsyncSession, user: SeededUser) -> None:
    """Turn the user off inside the caller's transaction."""
    await session.execute(
        text("UPDATE users SET is_active = false WHERE id = :user_id"), {"user_id": user.user_id}
    )


@pytest.mark.parametrize(
    ("meanwhile", "expected"),
    [
        ("admin_loses_the_permission", (403, "authz.missing_permission")),
        ("admin_is_deactivated", (401, "auth.not_authenticated")),
        ("admin_loses_a_privilege", (403, "user.not_manageable")),
        ("user_gains_privileges", (403, "user.not_manageable")),
    ],
)
async def test_rights_are_read_after_the_lock(
    meanwhile: str,
    expected: tuple[int, str],
    login_as: LoginAs,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """A change that commits while the request waits for the organization's row counts."""
    admin, target = org_users[("a", "hr_admin")], org_users[("a", "recruiter")]
    await add_custom_role(
        owner_engine, admin.org_id, "manager", {"user.view": "all", "role.manage": "all"}
    )
    client = await login_as("hr_admin")
    body = edit_body(target.username, ["recruiter"], display_name="Changed")
    before = await rows(owner_engine, target.org_id, "SELECT display_name FROM users ORDER BY id")
    async with session_factory_for(owner_engine)() as session, session.begin():
        await hold_organization(session, admin.org_id)
        editing = asyncio.create_task(client.put(f"{BASE}/{target.user_id}", json=body))
        state = await done_or_blocked(owner_engine, admin.org_id, editing)
        if meanwhile == "admin_loses_the_permission":
            await set_roles(session, admin, "viewer")
        elif meanwhile == "admin_is_deactivated":
            await deactivate(session, admin)
        elif meanwhile == "admin_loses_a_privilege":
            await set_roles(session, admin, "manager")
        else:
            await set_roles(session, target, "owner")
    response = await editing
    assert state == "blocked"
    assert refusal(response) == expected, response.text
    after = await rows(owner_engine, target.org_id, "SELECT display_name FROM users ORDER BY id")
    assert after == before


async def test_two_admins_cannot_remove_the_last_two_owners(
    login_as: LoginAs,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """The second waits for the first and then sees that one owner is left."""
    org_id = org_users[("a", "owner")].org_id
    first_owner, second_owner = org_users[("a", "owner")], org_users[("a", "hr_admin")]
    await give_roles(owner_engine, second_owner, "owner")
    await add_full_admins(
        owner_engine, org_id, org_users[("a", "viewer")], org_users[("a", "evaluator")]
    )
    one, other = await login_as("viewer"), await login_as("evaluator")
    locked, resume = pause_after(monkeypatch, orgs_repository, "lock_org")

    def demote(client: httpx.AsyncClient, owner: SeededUser) -> asyncio.Task[httpx.Response]:
        """Start replacing the owner's role."""
        body = edit_body(owner.username, ["viewer"], expected_role_keys=["owner"])
        return asyncio.create_task(client.put(f"{BASE}/{owner.user_id}", json=body))

    first = demote(one, first_owner)
    await asyncio.wait_for(locked.wait(), FAILSAFE_SECONDS)
    second = demote(other, second_owner)
    state = await done_or_blocked(owner_engine, org_id, second)
    resume.set()
    answers = [await first, await second]
    assert state == "blocked"
    assert answers[0].status_code == 200, answers[0].text
    assert refusal(answers[1]) == (409, "role.last_owner")


async def test_editing_does_not_block_a_new_session(
    login_as: LoginAs,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """The user's lock lets a session insert through, so a sign-in cannot deadlock with it."""
    target = org_users[("a", "recruiter")]
    client = await login_as("hr_admin")
    locked, resume = pause_after(monkeypatch, users_repository, "lock_user")
    body = edit_body(target.username, ["recruiter"])
    editing = asyncio.create_task(client.put(f"{BASE}/{target.user_id}", json=body))
    await asyncio.wait_for(locked.wait(), FAILSAFE_SECONDS)
    try:
        async with session_factory_for(owner_engine)() as session, session.begin():
            await set_org_context(session, target.org_id)
            # Fail instead of waiting when the insert is blocked.
            await session.execute(text("SET LOCAL lock_timeout = '2s'"))
            await sessions_repository.insert_session(
                session,
                org_id=target.org_id,
                user_id=target.user_id,
                token_hash=b"new" * 11,
                ttl_hours=1,
                mfa_verified=False,
            )
    finally:
        resume.set()
        response = await editing
    assert response.status_code == 200, response.text


async def test_a_username_from_before_the_format_rules_can_stay(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """Migrated email addresses keep working; only a newly chosen name is checked."""
    target = org_users[("a", "recruiter")]
    await rows(
        owner_engine,
        target.org_id,
        "UPDATE users SET username = 'a+b@x.test' WHERE id = :user_id",
        user_id=target.user_id,
    )
    admin = await login_as("hr_admin")
    kept = await edit(admin, target.user_id, role_keys=["viewer"])
    assert kept.status_code == 200, kept.text
    assert (kept.json()["username"], kept.json()["role_keys"]) == ("a+b@x.test", ["viewer"])
    before = await stored_state(owner_engine, target.org_id)
    # Another name, and the same one in other letter case, are new names.
    for username in ("a+c@x.test", "A+b@x.test"):
        refused = await edit(admin, target.user_id, username=username)
        assert refusal(refused) == (422, "user.invalid_username"), username
    assert await stored_state(owner_engine, target.org_id) == before


async def test_editing_an_inactive_user_does_not_reactivate_them(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """Roles of a deactivated user may change; they stay deactivated."""
    target = org_users[("a", "evaluator")]
    query = "SELECT is_active FROM users WHERE id = :user_id"
    await rows(
        owner_engine,
        target.org_id,
        "UPDATE users SET is_active = false WHERE id = :user_id",
        user_id=target.user_id,
    )
    response = await edit(await login_as("hr_admin"), target.user_id, role_keys=["viewer"])
    assert response.status_code == 200, response.text
    assert (response.json()["role_keys"], response.json()["is_active"]) == (["viewer"], False)
    stored = await rows(owner_engine, target.org_id, query, user_id=target.user_id)
    assert stored[0].is_active is False


# --- temporary password, deactivate, reactivate ---


async def act(
    client: httpx.AsyncClient, user_id: UUID | str, action: str, password: str = TEST_PASSWORD
) -> httpx.Response:
    """POST one of the actions on a user with the admin's own password."""
    return await client.post(f"{BASE}/{user_id}/{action}", json={"password": password})


async def is_active(owner_engine: AsyncEngine, user: SeededUser) -> bool:
    """The stored flag."""
    query = "SELECT is_active FROM users WHERE id = :user_id"
    return (await rows(owner_engine, user.org_id, query, user_id=user.user_id))[0].is_active


async def test_a_new_temporary_password_ends_sessions_and_sign_ins(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser, hr_admin_a: SeededUser
) -> None:
    """Only the new password signs in afterwards, and the authenticator is still asked for."""
    admin, signed_in, waiting = await clients(), await clients(), await clients()
    await sign_in_with_mfa(admin, org_a)
    _, codes = await sign_in_with_mfa(signed_in, hr_admin_a)
    assert (await login(waiting, hr_admin_a)).json() == {"status": "mfa_code"}

    with structlog.testing.capture_logs() as events:
        response = await act(admin, hr_admin_a.user_id, "temporary-password")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    temporary = response.json()["temporary_password"]
    assert response.json() == {"temporary_password": temporary}
    assert re.fullmatch(r"[a-z]+-[a-z]+-[1-9][0-9]", temporary)

    assert (await signed_in.get("/api/auth/me")).status_code == 401
    refused = await post_code(waiting, "verify", codes[0])
    assert refusal(refused) == (401, "auth.login_challenge_invalid")
    left = await user_rows(owner_engine, hr_admin_a)
    assert (left["sessions"], left["login_challenges"], left["mfa_credentials"]) == (0, 0, 1)
    assert left["mfa_recovery_codes"] == len(codes)
    stored = await rows(
        owner_engine,
        org_a.org_id,
        "SELECT password_expires_at - now() AS remaining FROM users WHERE id = :user_id",
        user_id=hr_admin_a.user_id,
    )
    assert 6.99 < stored[0].remaining.total_seconds() / 86400 <= 7

    assert refusal(await login(waiting, hr_admin_a)) == (401, "auth.invalid_credentials")
    renewed = SeededUser(org_a.org_id, hr_admin_a.user_id, hr_admin_a.username, temporary)
    assert (await login(waiting, renewed)).json() == {"status": "new_password"}
    assert (await choose(waiting)).json() == {"status": "mfa_code"}

    audited = await audit_actions(owner_engine, org_a.org_id, *ACTION_AUDITS)
    assert [(row.action, row.data) for row in audited] == [
        (
            "user.temporary_password_set",
            {"roles_before": ["hr_admin"], "roles_after": ["hr_admin"]},
        )
    ]
    trail = str(events) + audited[0].data_text
    for secret in (temporary, TEST_PASSWORD):
        assert secret not in trail


async def test_deactivating_ends_everything_and_reactivating_brings_nothing_back(
    clients: Any, owner_engine: AsyncEngine, org_a: SeededUser, hr_admin_a: SeededUser
) -> None:
    """The next request fails; the old session and sign-in stay dead, the password works."""
    admin, signed_in, waiting = await clients(), await clients(), await clients()
    await sign_in_with_mfa(admin, org_a)
    _, codes = await sign_in_with_mfa(signed_in, hr_admin_a)
    assert (await login(waiting, hr_admin_a)).json() == {"status": "mfa_code"}

    response = await act(admin, hr_admin_a.user_id, "deactivate")
    assert (response.status_code, response.content) == (204, b""), response.text
    assert response.headers["cache-control"] == "no-store"
    assert await is_active(owner_engine, hr_admin_a) is False
    assert (await signed_in.get("/api/auth/me")).status_code == 401
    left = await user_rows(owner_engine, hr_admin_a)
    assert (left["sessions"], left["login_challenges"], left["mfa_credentials"]) == (0, 0, 1)
    fresh = await clients()
    assert refusal(await login(fresh, hr_admin_a)) == (401, "auth.invalid_credentials")

    response = await act(admin, hr_admin_a.user_id, "reactivate")
    assert (response.status_code, response.content) == (204, b""), response.text
    assert await is_active(owner_engine, hr_admin_a) is True
    assert (await signed_in.get("/api/auth/me")).status_code == 401
    refused = await post_code(waiting, "verify", codes[0])
    assert refusal(refused) == (401, "auth.login_challenge_invalid")
    assert (await login(fresh, hr_admin_a)).json() == {"status": "mfa_code"}

    audited = await audit_actions(owner_engine, org_a.org_id, *ACTION_AUDITS)
    roles = {"roles_before": ["hr_admin"], "roles_after": ["hr_admin"]}
    assert [(row.action, row.data) for row in audited] == [
        ("user.deactivated", roles),
        ("user.reactivated", roles),
    ]


@pytest.mark.parametrize(("action", "active"), [("reactivate", True), ("deactivate", False)])
async def test_repeating_the_current_state_records_nothing(
    action: str,
    active: bool,
    login_as: LoginAs,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """204 and no audit row when the user already is as asked."""
    target = org_users[("a", "evaluator")]
    admin = await login_as("hr_admin")
    # A session of the user's own, which a repeat must leave alone too.
    await login_as("evaluator")
    await rows(
        owner_engine,
        target.org_id,
        "UPDATE users SET is_active = :active WHERE id = :user_id",
        active=active,
        user_id=target.user_id,
    )
    before = await stored_state(owner_engine, target.org_id)
    response = await act(admin, target.user_id, action)
    assert response.status_code == 204, response.text
    assert await stored_state(owner_engine, target.org_id) == before


async def test_an_inactive_user_may_get_a_temporary_password_and_stays_inactive(
    login_as: LoginAs,
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """A new password reactivates nobody."""
    target = org_users[("a", "evaluator")]
    admin = await login_as("hr_admin")
    assert (await act(admin, target.user_id, "deactivate")).status_code == 204
    response = await act(admin, target.user_id, "temporary-password")
    assert response.status_code == 200, response.text
    assert await is_active(owner_engine, target) is False
    renewed = SeededUser(
        target.org_id, target.user_id, target.username, response.json()["temporary_password"]
    )
    assert refusal(await login(client, renewed)) == (401, "auth.invalid_credentials")


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize(
    ("whom", "password", "expected"),
    [
        ("oneself", TEST_PASSWORD, (409, "user.own_account")),
        ("oneself", "wrong password", (401, "auth.invalid_credentials")),
        ("an_owner", TEST_PASSWORD, (403, "user.not_manageable")),
        ("another_organization", TEST_PASSWORD, (404, "resource.not_found")),
        ("nobody", TEST_PASSWORD, (404, "resource.not_found")),
        ("a_recruiter", "wrong password", (401, "auth.invalid_credentials")),
    ],
)
async def test_refused_actions_change_nothing(
    action: str,
    whom: str,
    password: str,
    expected: tuple[int, str],
    login_as: LoginAs,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """Requests the page never offers, by an HR Admin; the targets are signed in."""
    # A second owner, so that only the comparison of privileges protects the first.
    await give_roles(owner_engine, org_users[("a", "evaluator")], "owner")
    admin = await login_as("hr_admin")
    await login_as("owner")
    await login_as("owner", org="b")
    await login_as("recruiter")
    targets = {
        "oneself": org_users[("a", "hr_admin")],
        "an_owner": org_users[("a", "owner")],
        "another_organization": org_users[("b", "owner")],
        "a_recruiter": org_users[("a", "recruiter")],
    }
    target = targets.get(whom)
    org_id = org_users[("a", "owner")].org_id if target is None else target.org_id
    before = await stored_state(owner_engine, org_id)
    response = await act(admin, uuid4() if target is None else target.user_id, action, password)
    assert refusal(response) == expected, response.text
    assert response.headers["cache-control"] == "no-store"
    assert await stored_state(owner_engine, org_id) == before


@pytest.mark.parametrize(
    ("held", "refused", "allowed"),
    [
        ("role.manage", ("deactivate", "reactivate"), ("temporary-password", "reset-mfa")),
        ("user.deactivate", ("temporary-password", "reset-mfa"), ("deactivate", "reactivate")),
    ],
)
async def test_each_action_needs_its_permission(
    held: str,
    refused: tuple[str, ...],
    allowed: tuple[str, ...],
    login_as: LoginAs,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """role.manage gives passwords, user.deactivate turns users off and on."""
    admin, target = org_users[("a", "viewer")], org_users[("a", "recruiter")]
    await add_custom_role(owner_engine, admin.org_id, "custom", {held: "all"})
    await add_custom_role(owner_engine, admin.org_id, "nothing", {})
    await give_roles(owner_engine, admin, "custom")
    await give_roles(owner_engine, target, "nothing")
    client = await login_as("viewer")
    for action in refused:
        response = await act(client, target.user_id, action)
        assert refusal(response) == (403, "authz.missing_permission"), action
    for action in allowed:
        response = await act(client, target.user_id, action)
        assert response.status_code in (200, 204), (action, response.text)


async def test_the_last_owner_is_not_deactivated(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """Not even by someone with every privilege."""
    owner = org_users[("a", "owner")]
    await add_full_admins(owner_engine, owner.org_id, org_users[("a", "viewer")])
    admin = await login_as("viewer")
    await login_as("owner")
    before = await stored_state(owner_engine, owner.org_id)
    response = await act(admin, owner.user_id, "deactivate")
    assert refusal(response) == (409, "role.last_owner")
    assert await stored_state(owner_engine, owner.org_id) == before


async def test_two_admins_cannot_deactivate_the_last_two_owners(
    login_as: LoginAs,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """The second waits for the first and then sees that one owner is left."""
    org_id = org_users[("a", "owner")].org_id
    first_owner, second_owner = org_users[("a", "owner")], org_users[("a", "hr_admin")]
    await give_roles(owner_engine, second_owner, "owner")
    await add_full_admins(
        owner_engine, org_id, org_users[("a", "viewer")], org_users[("a", "evaluator")]
    )
    one, other = await login_as("viewer"), await login_as("evaluator")
    locked, resume = pause_after(monkeypatch, orgs_repository, "lock_org")
    first = asyncio.create_task(act(one, first_owner.user_id, "deactivate"))
    await asyncio.wait_for(locked.wait(), FAILSAFE_SECONDS)
    second = asyncio.create_task(act(other, second_owner.user_id, "deactivate"))
    state = await done_or_blocked(owner_engine, org_id, second)
    resume.set()
    answers = [await first, await second]
    assert state == "blocked"
    assert answers[0].status_code == 204, answers[0].text
    assert refusal(answers[1]) == (409, "role.last_owner")


async def test_two_owners_deactivate_each_other(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """One succeeds and one active owner is left, whichever way the race goes."""
    one, other = org_users[("a", "owner")], org_users[("a", "hr_admin")]
    await give_roles(owner_engine, other, "owner")
    # Refused after waiting, or picked by Postgres to break a deadlock of the two session rows.
    refusals = {(401, "auth.not_authenticated"), (503, "dependency.database_conflict")}
    # The interleaving is up to the event loop and the database, so the race is repeated.
    for _ in range(12):
        await rows(owner_engine, one.org_id, "UPDATE users SET is_active = true")
        first, second = await login_as("owner"), await login_as("hr_admin")
        answers = await asyncio.gather(
            act(first, other.user_id, "deactivate"), act(second, one.user_id, "deactivate")
        )
        won = [answer for answer in answers if answer.status_code == 204]
        lost = [refusal(answer) for answer in answers if answer.status_code != 204]
        assert len(won) == 1 and lost[0] in refusals, [answer.text for answer in answers]
        assert sorted(
            [await is_active(owner_engine, one), await is_active(owner_engine, other)]
        ) == [
            False,
            True,
        ]


@pytest.mark.parametrize("old_password", ["ordinary", "temporary"])
@pytest.mark.parametrize("first", ["sign_in", "reset"])
async def test_reset_during_sign_in(
    first: str,
    old_password: str,
    login_as: LoginAs,
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    org_users: OrgUsers,
) -> None:
    """Whichever takes the user's row first, nothing from the old password survives."""
    target = org_users[("a", "recruiter")]
    if old_password == "temporary":
        target = await make_temporary(owner_engine, target)
    admin = await login_as("hr_admin")
    # The sign-in pauses holding the row; the reset pauses after its first write.
    paused = "lock_login" if first == "sign_in" else "set_password"
    locked, resume = pause_after(monkeypatch, users_repository, paused)
    requests = {
        "sign_in": lambda: login(client, target),
        "reset": lambda: act(admin, target.user_id, "temporary-password"),
    }
    second = "reset" if first == "sign_in" else "sign_in"
    running = {first: asyncio.create_task(requests[first]())}
    await asyncio.wait_for(locked.wait(), FAILSAFE_SECONDS)
    running[second] = asyncio.create_task(requests[second]())
    state = await done_or_blocked(owner_engine, target.org_id, running[second])
    resume.set()
    signed_in, reset = await running["sign_in"], await running["reset"]
    assert state == "blocked"
    assert reset.status_code == 200, reset.text
    if first == "sign_in":
        assert signed_in.status_code == 200, signed_in.text
    else:
        assert refusal(signed_in) == (401, "auth.invalid_credentials")
    left = await user_rows(owner_engine, target)
    assert (left["sessions"], left["login_challenges"]) == (0, 0)
    assert (await client.get("/api/auth/me")).status_code == 401


@pytest.mark.parametrize("first", ["sign_in", "action"])
@pytest.mark.parametrize(
    ("route", "action"),
    [
        ("verify", "temporary-password"),
        ("verify", "deactivate"),
        ("verify", "reset-mfa"),
        ("setup", "temporary-password"),
        ("setup", "deactivate"),
    ],
)
async def test_waiting_for_a_code_ends_with_no_session(
    route: str,
    action: str,
    first: str,
    clients: Any,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    hr_admin_a: SeededUser,
) -> None:
    """A code or setup that races the change opens no lasting session, in either order."""
    admin, waiting = await clients(), await clients()
    await sign_in_with_mfa(admin, org_a)
    if route == "verify":
        secret = await enroll(waiting, hr_admin_a)
        assert (await login(waiting, hr_admin_a)).json() == {"status": "mfa_code"}
    else:
        secret = (await login(waiting, hr_admin_a)).json()["secret"]
    # The sign-in pauses holding its challenge; the action pauses after deleting it.
    paused = "lock_live" if first == "sign_in" else "delete_for_user"
    locked, resume = pause_after(monkeypatch, challenges_repository, paused)
    requests = {
        "sign_in": lambda: post_code(waiting, route, code_for(secret)),
        "action": lambda: act(admin, hr_admin_a.user_id, action),
    }
    second = "action" if first == "sign_in" else "sign_in"
    running = {first: asyncio.create_task(requests[first]())}
    await asyncio.wait_for(locked.wait(), FAILSAFE_SECONDS)
    running[second] = asyncio.create_task(requests[second]())
    state = await done_or_blocked(owner_engine, org_a.org_id, running[second])
    resume.set()
    signed_in, changed = await running["sign_in"], await running["action"]
    assert state == "blocked"
    assert changed.status_code in (200, 204), changed.text
    if first == "sign_in":
        assert signed_in.status_code == 200, signed_in.text
    else:
        assert refusal(signed_in) == (401, "auth.login_challenge_invalid")
    left = await user_rows(owner_engine, hr_admin_a)
    assert (left["sessions"], left["login_challenges"]) == (0, 0)
    assert (await waiting.get("/api/auth/me")).status_code == 401


# --- an account-page change against a deactivation ---

# The user has one session in these: with a second one the two sides can deadlock, which is
# answered by the retryable 503 dependency.database_conflict.


async def new_codes(client: httpx.AsyncClient, code: str) -> httpx.Response:
    """Ask for new recovery codes; the change gives the session a new token."""
    body = {"password": TEST_PASSWORD, "code": code}
    return await client.post("/api/auth/mfa/recovery-codes", json=body)


async def test_a_deactivation_ends_the_session_that_an_account_change_renewed(
    clients: Any,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    hr_admin_a: SeededUser,
) -> None:
    """A deactivation that waited for a new token deletes the session under that token."""
    admin, target = await clients(), await clients()
    await sign_in_with_mfa(admin, org_a)
    _, codes = await sign_in_with_mfa(target, hr_admin_a)
    assert (await user_rows(owner_engine, hr_admin_a))["sessions"] == 1
    rotated, resume = pause_after(monkeypatch, sessions_repository, "rotate_session")

    changing = asyncio.create_task(new_codes(target, codes[1]))
    await asyncio.wait_for(rotated.wait(), FAILSAFE_SECONDS)
    deactivating = asyncio.create_task(act(admin, hr_admin_a.user_id, "deactivate"))
    state = await done_or_blocked(owner_engine, org_a.org_id, deactivating)
    resume.set()
    changed, deactivated = await changing, await deactivating

    assert state == "blocked"
    assert changed.status_code == 200, changed.text
    assert deactivated.status_code == 204, deactivated.text
    left = await user_rows(owner_engine, hr_admin_a)
    assert (left["sessions"], left["login_challenges"]) == (0, 0)
    assert (await target.get("/api/auth/me")).status_code == 401


async def test_an_account_change_whose_session_a_deactivation_ended_is_undone(
    clients: Any,
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    hr_admin_a: SeededUser,
) -> None:
    """A request let in before the deactivation committed changes nothing and is refused."""
    admin, target = await clients(), await clients()
    await sign_in_with_mfa(admin, org_a)
    _, codes = await sign_in_with_mfa(target, hr_admin_a)
    assert (await user_rows(owner_engine, hr_admin_a))["sessions"] == 1
    before = await unused_code_hashes(owner_engine, hr_admin_a)
    deleted, resume = pause_after(monkeypatch, sessions_repository, "delete_sessions_of_user")

    deactivating = asyncio.create_task(act(admin, hr_admin_a.user_id, "deactivate"))
    await asyncio.wait_for(deleted.wait(), FAILSAFE_SECONDS)
    changing = asyncio.create_task(new_codes(target, codes[1]))
    state = await done_or_blocked(owner_engine, org_a.org_id, changing)
    resume.set()
    deactivated, changed = await deactivating, await changing

    assert state == "blocked"
    assert deactivated.status_code == 204, deactivated.text
    assert refusal(changed) == (401, "auth.not_authenticated")
    assert await unused_code_hashes(owner_engine, hr_admin_a) == before
    left = await user_rows(owner_engine, hr_admin_a)
    assert (left["sessions"], left["login_challenges"]) == (0, 0)


async def test_reactivating_revives_no_sign_in_of_a_user_switched_off_by_other_means(
    login_as: LoginAs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """Switched off by SQL, the sessions are still there; reactivation deletes them."""
    target = org_users[("a", "evaluator")]
    admin, signed_in = await login_as("hr_admin"), await login_as("evaluator")
    await rows(
        owner_engine,
        target.org_id,
        "UPDATE users SET is_active = false WHERE id = :user_id",
        user_id=target.user_id,
    )
    await rows(
        owner_engine,
        target.org_id,
        "INSERT INTO login_challenges (org_id, user_id, token_hash, purpose, expires_at) "
        "VALUES (:org_id, :user_id, 'waiting', 'code', now() + interval '5 minutes')",
        org_id=target.org_id,
        user_id=target.user_id,
    )
    left = await user_rows(owner_engine, target)
    assert (left["sessions"], left["login_challenges"]) == (1, 1)

    response = await act(admin, target.user_id, "reactivate")

    assert response.status_code == 204, response.text
    assert (await signed_in.get("/api/auth/me")).status_code == 401
    left = await user_rows(owner_engine, target)
    assert (left["sessions"], left["login_challenges"]) == (0, 0)
