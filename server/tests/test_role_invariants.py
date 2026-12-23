"""Role safety rules: an org always keeps an owner and nobody removes their own role.manage."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core.db import set_org_context
from openflow.core.errors import AppError
from openflow.services.orgs import CreatedOrg, create_org
from openflow.services.roles import (
    PRESET_ROLES,
    assert_not_removing_own_role_manage,
    assert_owner_invariant,
)


async def make_org(session: AsyncSession) -> CreatedOrg:
    """Create an org with its owner."""
    return await create_org(
        session,
        name="Org A",
        slug="org-a",
        owner_username="a@x.test",
        owner_password="correct horse",
        owner_display_name="A",
    )


async def test_owner_invariant_holds_after_create(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    await assert_owner_invariant(owner_session, created.org_id)


async def test_last_owner_cannot_be_removed(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    await set_org_context(owner_session, created.org_id)
    # Deactivating the only owner leaves the org without one.
    await owner_session.execute(text("UPDATE users SET is_active = false"))
    with pytest.raises(AppError) as raised:
        await assert_owner_invariant(owner_session, created.org_id)
    assert raised.value.code == "role.last_owner"


async def test_owner_role_unassigned_violates_invariant(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    await owner_session.execute(text("DELETE FROM user_roles"))
    with pytest.raises(AppError) as raised:
        await assert_owner_invariant(owner_session, created.org_id)
    assert raised.value.code == "role.last_owner"


async def test_cannot_remove_own_role_manage(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    for new_keys in (["viewer"], ["recruiter", "evaluator"], []):
        with pytest.raises(AppError) as raised:
            await assert_not_removing_own_role_manage(
                owner_session, created.owner_user_id, new_keys
            )
        assert raised.value.code == "role.self_lockout"


async def test_keeping_role_manage_is_allowed(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    await assert_not_removing_own_role_manage(
        owner_session, created.owner_user_id, ["hr_admin", "viewer"]
    )
    await assert_not_removing_own_role_manage(owner_session, created.owner_user_id, ["owner"])


def test_viewer_preset_has_no_jobs_view() -> None:
    """The viewer's catch-all view rule must not reach the operations keys."""
    assert not {"jobs.view", "jobs.retry"} & PRESET_ROLES["viewer"].grants.keys()


def test_owner_and_hr_admin_get_jobs_permissions() -> None:
    """Owner and hr_admin hold both operations keys at scope all; no other preset does."""
    for role_key in ("owner", "hr_admin"):
        grants = PRESET_ROLES[role_key].grants
        assert grants["jobs.view"] == "all"
        assert grants["jobs.retry"] == "all"
    for role_key in ("recruiter", "hiring_manager", "evaluator", "viewer"):
        assert not {"jobs.view", "jobs.retry"} & PRESET_ROLES[role_key].grants.keys()


def test_only_owner_and_hr_admin_see_the_user_list() -> None:
    """user.view is held by owner and hr_admin at scope all; no other preset has it."""
    for role_key in ("owner", "hr_admin"):
        assert PRESET_ROLES[role_key].grants["user.view"] == "all"
    for role_key in ("recruiter", "hiring_manager", "evaluator", "viewer"):
        assert "user.view" not in PRESET_ROLES[role_key].grants
