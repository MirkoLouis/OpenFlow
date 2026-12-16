"""The notify_role job handler: who is notified, exactly once, and what is recorded."""

import random
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from openflow.core.db import session_factory_for, set_org_context
from openflow.core.errors import AppError
from openflow.services import recipients
from openflow.services.moves import VIEW_PERMISSION
from openflow.worker.handlers import JobContext, build_handlers
from openflow.worker.runner import Worker, WorkerConfig
from tests.conftest import (
    LoginAs,
    OrgUsers,
    SeededJobs,
    seed_application,
    seed_user_with_role,
)
from tests.test_outbox import jobs_of, post_move
from tests.worker.test_runner import attempts_of, job_row, owner_sql


def make_worker(app_engine: AsyncEngine, handlers: Any = None) -> Worker:
    """A worker on the app role with a seeded rng."""
    config = WorkerConfig(worker_id="notify-worker", lease=timedelta(seconds=60))
    return Worker(
        session_factory_for(app_engine),
        config,
        handlers=handlers or build_handlers(None),
        rng=random.Random(5),
    )


async def add_to_team(owner_engine: AsyncEngine, org_id: UUID, job_id: UUID, user_id: UUID) -> None:
    """Put the user on the job's team."""
    await owner_sql(
        owner_engine,
        org_id,
        "INSERT INTO job_team (org_id, job_id, user_id) VALUES (:o, :j, :u)",
        o=org_id,
        j=job_id,
        u=user_id,
    )


async def give_role(owner_engine: AsyncEngine, org_id: UUID, user_id: UUID, role_key: str) -> None:
    """Assign one more preset role to the user."""
    await owner_sql(
        owner_engine,
        org_id,
        "INSERT INTO user_roles (org_id, user_id, role_id) "
        "SELECT org_id, :u, id FROM roles WHERE key = :k",
        u=user_id,
        k=role_key,
    )


async def notifications_of(owner_engine: AsyncEngine, org_id: UUID) -> list[Any]:
    """Every notification of the org, oldest first."""
    return await owner_sql(owner_engine, org_id, "SELECT * FROM notifications ORDER BY id")


async def created_audits(owner_engine: AsyncEngine, org_id: UUID) -> list[Any]:
    """The org's notification.created audit rows."""
    return await owner_sql(
        owner_engine, org_id, "SELECT * FROM audit_log WHERE action = 'notification.created'"
    )


async def enter_interview_loop(
    login_as: LoginAs, owner_engine: AsyncEngine, jobs: SeededJobs
) -> tuple[UUID, UUID]:
    """Move a Tech application into interview_loop (gate overridden); return (application, job)."""
    application_id, _ = await seed_application(owner_engine, jobs, "tech_screen", tech=True)
    client = await login_as("hr_admin")
    response = await post_move(
        client, application_id, "interview_loop", override_gate=True, reason="test setup"
    )
    assert response.status_code == 200, response.text
    (job,) = await jobs_of(owner_engine, jobs.org_id, application_id)
    assert job.kind == "notify_role"
    return application_id, job.id


@pytest_asyncio.fixture
async def team_evaluator(
    owner_engine: AsyncEngine, jobs_a: SeededJobs, org_users: OrgUsers
) -> UUID:
    """Org A's evaluator, placed on the Tech job's team."""
    user_id = org_users[("a", "evaluator")].user_id
    await add_to_team(owner_engine, jobs_a.org_id, jobs_a.tech_job_id, user_id)
    return user_id


async def test_evaluator_on_team_gets_one_notification(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    team_evaluator: UUID,
) -> None:
    """The team's evaluator gets one unread message linking to the application, audited once."""
    application_id, job_id = await enter_interview_loop(login_as, owner_engine, jobs_a)
    worker = make_worker(app_engine)
    assert await worker.drain() == 1
    assert (await job_row(owner_engine, jobs_a.org_id, job_id)).status == "succeeded"
    (row,) = await notifications_of(owner_engine, jobs_a.org_id)
    job = await owner_sql(
        owner_engine, jobs_a.org_id, "SELECT title FROM jobs WHERE id = :j", j=jobs_a.tech_job_id
    )
    assert row.user_id == team_evaluator
    assert row.kind == "stage_entered"
    assert row.title == "Ann entered Interview loop"
    assert row.body == job[0].title
    assert row.link == f"/jobs/{jobs_a.tech_job_id}/applications/{application_id}"
    assert row.created_by_job_id == job_id
    assert row.read_at is None
    (audit,) = await created_audits(owner_engine, jobs_a.org_id)
    assert audit.actor_id is None
    assert (audit.entity_type, audit.entity_id) == ("application", application_id)
    assert audit.data == {
        "job_id": str(job_id),
        "kind": "stage_entered",
        "user_ids": [str(team_evaluator)],
    }
    # Nothing is left to do, so nothing is added.
    assert await worker.drain() == 0
    assert len(await notifications_of(owner_engine, jobs_a.org_id)) == 1


async def test_evaluator_off_team_gets_none(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    team_evaluator: UUID,
) -> None:
    """A second evaluator who is not on the team is out of scope and gets nothing."""
    await seed_user_with_role(
        owner_engine, org_id=jobs_a.org_id, username="off-team@x.test", role_key="evaluator"
    )
    await enter_interview_loop(login_as, owner_engine, jobs_a)
    await make_worker(app_engine).drain()
    rows = await notifications_of(owner_engine, jobs_a.org_id)
    assert [row.user_id for row in rows] == [team_evaluator]


async def test_user_with_two_roles_is_notified_once(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    team_evaluator: UUID,
) -> None:
    """Holding a second role does not duplicate the message."""
    await give_role(owner_engine, jobs_a.org_id, team_evaluator, "hiring_manager")
    await enter_interview_loop(login_as, owner_engine, jobs_a)
    await make_worker(app_engine).drain()
    rows = await notifications_of(owner_engine, jobs_a.org_id)
    assert [row.user_id for row in rows] == [team_evaluator]


async def test_inactive_user_is_not_notified(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    team_evaluator: UUID,
) -> None:
    """A deactivated team member gets nothing."""
    await enter_interview_loop(login_as, owner_engine, jobs_a)
    await owner_sql(
        owner_engine,
        jobs_a.org_id,
        "UPDATE users SET is_active = false WHERE id = :u",
        u=team_evaluator,
    )
    await make_worker(app_engine).drain()
    assert await notifications_of(owner_engine, jobs_a.org_id) == []


async def test_other_org_is_never_notified(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    jobs_b: SeededJobs,
    org_users: OrgUsers,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    team_evaluator: UUID,
) -> None:
    """Org B's evaluator, on org B's Tech team, sees nothing of org A's move."""
    await add_to_team(
        owner_engine, jobs_b.org_id, jobs_b.tech_job_id, org_users[("b", "evaluator")].user_id
    )
    await enter_interview_loop(login_as, owner_engine, jobs_a)
    await make_worker(app_engine).drain()
    assert len(await notifications_of(owner_engine, jobs_a.org_id)) == 1
    assert await notifications_of(owner_engine, jobs_b.org_id) == []


async def test_no_recipients_succeeds_with_a_note(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    """With an empty team the job succeeds and its attempt says why nobody was notified."""
    _, job_id = await enter_interview_loop(login_as, owner_engine, jobs_a)
    await make_worker(app_engine).drain()
    job = await job_row(owner_engine, jobs_a.org_id, job_id)
    assert (job.status, job.last_error) == ("succeeded", None)
    (attempt,) = await attempts_of(owner_engine, jobs_a.org_id, job_id)
    assert attempt.outcome == "succeeded"
    assert attempt.error["code"] == "notification.no_recipients"
    assert await notifications_of(owner_engine, jobs_a.org_id) == []
    assert await created_audits(owner_engine, jobs_a.org_id) == []


async def test_failure_after_insert_leaves_no_notification(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    team_evaluator: UUID,
) -> None:
    """A failure after the insert rolls it back; the retry delivers exactly one message."""
    _, job_id = await enter_interview_loop(login_as, owner_engine, jobs_a)
    handlers = dict(build_handlers(None))
    real_handler = handlers["notify_role"]
    seen: list[int] = []

    async def fail_once(session: AsyncSession, ctx: JobContext) -> AppError | None:
        """Run the real handler, then fail on the first attempt only."""
        note = await real_handler(session, ctx)
        seen.append(ctx.attempt)
        if ctx.attempt == 1:
            raise ConnectionResetError("after the insert")
        return note

    handlers["notify_role"] = fail_once
    worker = make_worker(app_engine, handlers)
    await worker.drain()
    assert await notifications_of(owner_engine, jobs_a.org_id) == []
    # An unexpected error dead-letters, so requeue the job as the ops retry would.
    await owner_sql(
        owner_engine,
        jobs_a.org_id,
        "UPDATE background_jobs SET status = 'queued', run_at = now(), finished_at = NULL "
        "WHERE id = :j",
        j=job_id,
    )
    await worker.drain()
    assert seen == [1, 2]
    assert len(await notifications_of(owner_engine, jobs_a.org_id)) == 1
    assert len(await created_audits(owner_engine, jobs_a.org_id)) == 1


@pytest.mark.parametrize(
    "revocation",
    [
        "DELETE FROM user_roles WHERE user_id = :u",
        "UPDATE users SET is_active = false WHERE id = :u",
        "DELETE FROM role_grants WHERE permission_key = 'application.view' "
        "AND role_id IN (SELECT role_id FROM user_roles WHERE user_id = :u)",
    ],
    ids=["role_removed", "user_deactivated", "permission_removed"],
)
async def test_revoked_access_applies_to_the_next_lookup(
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    team_evaluator: UUID,
    revocation: str,
) -> None:
    """Least privilege: a lookup never reuses access that another process has since revoked."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "interview_loop", tech=True)

    async def reachable() -> set[UUID]:
        """Evaluators the worker would notify about the application right now."""
        async with session_factory_for(app_engine)() as session, session.begin():
            await set_org_context(session, jobs_a.org_id)
            principals = await recipients.active_principals(session, jobs_a.org_id)
            holders = [p for p in principals if "evaluator" in p.role_keys]
            covered = await recipients.in_application_scope(
                session, holders, VIEW_PERMISSION, application_id
            )
        return {principal.user_id for principal in covered}

    assert await reachable() == {team_evaluator}
    # Written on another connection, as the API or the CLI would do it.
    await owner_sql(owner_engine, jobs_a.org_id, revocation, u=team_evaluator)
    assert await reachable() == set()
