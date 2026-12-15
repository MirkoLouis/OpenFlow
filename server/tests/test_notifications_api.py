"""Notifications API: own rows only, unread count, read once, read all up to the seen one."""

from typing import Any
from uuid import UUID, uuid7

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import LoginAs, OrgUsers, SeededUser
from tests.worker.test_runner import owner_sql


async def add_notifications(owner_engine: AsyncEngine, user: SeededUser, count: int) -> list[UUID]:
    """Insert unread notifications for the user, one job each; ids oldest first."""
    ids: list[UUID] = []
    for number in range(count):
        (row,) = await owner_sql(
            owner_engine,
            user.org_id,
            "WITH job AS (INSERT INTO background_jobs (org_id, kind, idempotency_key) "
            "VALUES (:o, 'notify_role', :k) RETURNING id) "
            "INSERT INTO notifications "
            "(org_id, user_id, kind, title, body, link, created_by_job_id) "
            "SELECT :o, :u, 'stage_entered', :t, 'b', '/jobs', id FROM job RETURNING id",
            o=user.org_id,
            u=user.user_id,
            k=str(uuid7()),
            t=f"n{number}",
        )
        ids.append(row.id)
    return ids


async def unread_ids(owner_engine: AsyncEngine, org_id: UUID) -> set[UUID]:
    """Ids of every unread notification of the org."""
    rows = await owner_sql(
        owner_engine, org_id, "SELECT id FROM notifications WHERE read_at IS NULL"
    )
    return {row.id for row in rows}


async def audits(owner_engine: AsyncEngine, org_id: UUID, action: str) -> list[Any]:
    """The org's audit rows of one action."""
    return await owner_sql(
        owner_engine, org_id, "SELECT * FROM audit_log WHERE action = :a", a=action
    )


async def test_list_is_own_newest_first_with_unread_count(
    login_as: LoginAs, org_users: OrgUsers, owner_engine: AsyncEngine
) -> None:
    """The newest 30 of the caller's rows; the unread count covers all of them."""
    evaluator = org_users[("a", "evaluator")]
    own = await add_notifications(owner_engine, evaluator, 31)
    await add_notifications(owner_engine, org_users[("a", "recruiter")], 1)
    response = await (await login_as("evaluator")).get("/api/notifications")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["id"] for item in body["items"]] == [str(i) for i in reversed(own[1:])]
    assert body["unread_count"] == 31
    assert set(body["items"][0]) == {
        "id",
        "kind",
        "title",
        "body",
        "link",
        "read_at",
        "created_at",
    }


async def test_read_marks_once_and_audits_once(
    login_as: LoginAs, org_users: OrgUsers, owner_engine: AsyncEngine
) -> None:
    """Reading twice is harmless: the first time stands and one audit row exists."""
    evaluator = org_users[("a", "evaluator")]
    (notification_id,) = await add_notifications(owner_engine, evaluator, 1)
    client = await login_as("evaluator")
    read_times: list[Any] = []
    for _ in range(2):
        response = await client.post(f"/api/notifications/{notification_id}/read")
        assert response.status_code == 204, response.text
        (row,) = await owner_sql(owner_engine, evaluator.org_id, "SELECT * FROM notifications")
        read_times.append(row.read_at)
    assert read_times[0] is not None
    assert read_times[0] == read_times[1]
    (audit,) = await audits(owner_engine, evaluator.org_id, "notification.read")
    assert (audit.actor_id, audit.entity_id) == (evaluator.user_id, notification_id)


async def test_user_cannot_read_another_users_notification(
    login_as: LoginAs, org_users: OrgUsers, owner_engine: AsyncEngine
) -> None:
    """Same org, other user: not found, and the row stays unread."""
    evaluator = org_users[("a", "evaluator")]
    (notification_id,) = await add_notifications(owner_engine, evaluator, 1)
    response = await (await login_as("owner")).post(f"/api/notifications/{notification_id}/read")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "resource.not_found"
    assert await unread_ids(owner_engine, evaluator.org_id) == {notification_id}


async def test_other_org_notification_is_not_found(
    login_as: LoginAs, org_users: OrgUsers, owner_engine: AsyncEngine
) -> None:
    """Another org's notification is hidden by RLS."""
    other = org_users[("b", "evaluator")]
    (notification_id,) = await add_notifications(owner_engine, other, 1)
    client = await login_as("evaluator")
    response = await client.post(f"/api/notifications/{notification_id}/read")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "resource.not_found"
    assert await unread_ids(owner_engine, other.org_id) == {notification_id}


async def test_read_all_keeps_newer_notifications_unread(
    login_as: LoginAs, org_users: OrgUsers, owner_engine: AsyncEngine
) -> None:
    """A message newer than the last one the caller saw stays unread."""
    evaluator = org_users[("a", "evaluator")]
    ids = await add_notifications(owner_engine, evaluator, 3)
    client = await login_as("evaluator")
    response = await client.post("/api/notifications/read-all", json={"up_to": str(ids[1])})
    assert response.status_code == 204, response.text
    assert await unread_ids(owner_engine, evaluator.org_id) == {ids[2]}
    (audit,) = await audits(owner_engine, evaluator.org_id, "notification.read_all")
    assert audit.data == {"up_to": str(ids[1]), "count": 2}
    # Nothing changes the second time, so nothing is audited.
    await client.post("/api/notifications/read-all", json={"up_to": str(ids[1])})
    assert len(await audits(owner_engine, evaluator.org_id, "notification.read_all")) == 1


async def test_read_all_leaves_other_users_unread(
    login_as: LoginAs, org_users: OrgUsers, owner_engine: AsyncEngine
) -> None:
    """Only the caller's rows are marked."""
    (other_id,) = await add_notifications(owner_engine, org_users[("a", "recruiter")], 1)
    (own_id,) = await add_notifications(owner_engine, org_users[("a", "evaluator")], 1)
    client = await login_as("evaluator")
    response = await client.post("/api/notifications/read-all", json={"up_to": str(own_id)})
    assert response.status_code == 204
    assert await unread_ids(owner_engine, org_users[("a", "evaluator")].org_id) == {other_id}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/notifications"),
        ("POST", "/api/notifications/read-all"),
        ("POST", "/api/notifications/00000000-0000-7000-8000-000000000001/read"),
    ],
)
async def test_anonymous_is_rejected(client: httpx.AsyncClient, method: str, path: str) -> None:
    """Every route needs a session."""
    body = {"up_to": "00000000-0000-7000-8000-000000000001"} if "read-all" in path else None
    response = await client.request(method, path, json=body)
    assert response.status_code == 401
