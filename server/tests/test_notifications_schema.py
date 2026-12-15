"""notifications table: composite FKs, one row per job and user, app-route links, grants."""

from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.conftest import TwoOrgs, set_context

INSERT_NOTIFICATION_SQL = text(
    "INSERT INTO notifications (org_id, user_id, kind, title, body, link, created_by_job_id) "
    "VALUES (:org, :user, 'stage_entered', 't', 'b', :link, :job)"
)


async def own_ids(connection: AsyncConnection, org_id: UUID) -> dict[str, object]:
    """Valid bind values of org A: its user and a fresh background job (context already set)."""
    user_id = (await connection.execute(text("SELECT id FROM users"))).scalar_one()
    job_id = (
        await connection.execute(
            text(
                "INSERT INTO background_jobs (org_id, kind, idempotency_key) "
                "VALUES (:org, 'notify_role', 'schema-test') RETURNING id"
            ),
            {"org": org_id},
        )
    ).scalar_one()
    return {"org": org_id, "user": user_id, "job": job_id, "link": "/jobs/1"}


async def test_cross_org_user_rejected(app_conn: AsyncConnection, two_orgs: TwoOrgs) -> None:
    """An own-org row cannot name another org's user."""
    await set_context(app_conn, two_orgs.a)
    params = await own_ids(app_conn, two_orgs.a)
    with pytest.raises(IntegrityError, match="foreign key"):
        await app_conn.execute(INSERT_NOTIFICATION_SQL, params | {"user": two_orgs.user_b})


async def test_cross_org_job_rejected(app_conn: AsyncConnection, two_orgs: TwoOrgs) -> None:
    """An own-org row cannot name another org's background job."""
    await set_context(app_conn, two_orgs.a)
    params = await own_ids(app_conn, two_orgs.a)
    other_job = two_orgs.engine_b["background_job"]
    with pytest.raises(IntegrityError, match="foreign key"):
        await app_conn.execute(INSERT_NOTIFICATION_SQL, params | {"job": other_job})


async def test_one_notification_per_job_and_user(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """The same job cannot notify the same user twice."""
    await set_context(app_conn, two_orgs.a)
    params = await own_ids(app_conn, two_orgs.a)
    await app_conn.execute(INSERT_NOTIFICATION_SQL, params)
    with pytest.raises(IntegrityError, match="unique"):
        await app_conn.execute(INSERT_NOTIFICATION_SQL, params)


@pytest.mark.parametrize("link", ["https://evil.test", "//evil.test"])
async def test_link_must_be_an_app_route(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, link: str
) -> None:
    """Absolute and protocol-relative URLs are rejected by the CHECK."""
    await set_context(app_conn, two_orgs.a)
    params = await own_ids(app_conn, two_orgs.a)
    with pytest.raises(IntegrityError, match="notifications_link_is_app_route"):
        await app_conn.execute(INSERT_NOTIFICATION_SQL, params | {"link": link})


async def test_app_role_cannot_delete_notifications(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """The app role has no DELETE grant."""
    await set_context(app_conn, two_orgs.a)
    with pytest.raises(DBAPIError, match="permission denied"):
        await app_conn.execute(text("DELETE FROM notifications"))
