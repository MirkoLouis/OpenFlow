"""The remind_after_days job handler: due time, who is reminded, and stale reminders."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.db import session_factory_for, set_org_context
from openflow.engine.definition import StageDefinition
from openflow.repositories import transitions as transitions_repository
from openflow.services import outbox
from tests.actions.test_notify_role import make_worker, notifications_of
from tests.conftest import OrgUsers, SeededJobs, seed_application
from tests.worker.test_runner import attempts_of, job_row, owner_sql


def reminding_stage(key: str) -> StageDefinition:
    """A stage whose only on_enter action is a three-day reminder."""
    return StageDefinition.model_validate(
        {
            "key": key,
            "name": key,
            "milestone": "screening",
            "form_key": None,
            "gate": None,
            "transitions": [],
            "allowed_roles": [],
            "on_enter": [{"type": "remind_after_days", "days": 3}],
        }
    )


async def enter_stage(
    owner_engine: AsyncEngine, org_id: UUID, application_id: UUID, to_stage: str
) -> UUID:
    """Append a transition into the stage and make it current; return the transition id."""
    (row,) = await owner_sql(
        owner_engine,
        org_id,
        "INSERT INTO stage_transitions (org_id, application_id, to_stage) "
        "VALUES (:o, :a, :s) RETURNING id",
        o=org_id,
        a=application_id,
        s=to_stage,
    )
    await owner_sql(
        owner_engine,
        org_id,
        "UPDATE applications SET current_stage_key = :s WHERE id = :a",
        s=to_stage,
        a=application_id,
    )
    return row.id


async def queue_reminder(
    owner_engine: AsyncEngine, app_engine: AsyncEngine, jobs: SeededJobs, stage: str
) -> tuple[UUID, UUID]:
    """A DepEd application entering the stage with a reminder queued; (application, job)."""
    application_id, _ = await seed_application(owner_engine, jobs, stage)
    transition_id = await enter_stage(owner_engine, jobs.org_id, application_id, stage)
    async with session_factory_for(app_engine)() as session, session.begin():
        await set_org_context(session, jobs.org_id)
        (job_id,) = await outbox.enqueue_stage_actions(
            session,
            org_id=jobs.org_id,
            application_id=application_id,
            transition_id=transition_id,
            stage=reminding_stage(stage),
        )
    return application_id, job_id


async def make_due(owner_engine: AsyncEngine, org_id: UUID, job_id: UUID) -> None:
    """Let the reminder's delay pass."""
    await owner_sql(
        owner_engine, org_id, "UPDATE background_jobs SET run_at = now() WHERE id = :j", j=job_id
    )


async def assert_stale(owner_engine: AsyncEngine, org_id: UUID, job_id: UUID) -> None:
    """The job succeeded without notifying anyone and its attempt says the reminder was stale."""
    job = await job_row(owner_engine, org_id, job_id)
    assert (job.status, job.last_error) == ("succeeded", None)
    (attempt,) = await attempts_of(owner_engine, org_id, job_id)
    assert attempt.outcome == "succeeded"
    assert attempt.error["code"] == "reminder.stale"
    assert await notifications_of(owner_engine, org_id) == []


async def test_reminder_is_not_claimed_before_it_is_due(
    jobs_a: SeededJobs, org_users: OrgUsers, owner_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    """The job waits for its days to pass."""
    _, job_id = await queue_reminder(owner_engine, app_engine, jobs_a, "assessment")
    assert await make_worker(app_engine).drain() == 0
    assert (await job_row(owner_engine, jobs_a.org_id, job_id)).status == "queued"


async def test_due_reminder_notifies_who_can_act(
    jobs_a: SeededJobs, org_users: OrgUsers, owner_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    """Only a holder of both the stage role and application.move in scope is reminded."""
    application_id, job_id = await queue_reminder(owner_engine, app_engine, jobs_a, "initial_eval")
    await make_due(owner_engine, jobs_a.org_id, job_id)
    assert await make_worker(app_engine).drain() == 1
    (row,) = await notifications_of(owner_engine, jobs_a.org_id)
    (stage,) = await owner_sql(
        owner_engine,
        jobs_a.org_id,
        "SELECT stage ->> 'name' AS name FROM pipeline_versions, "
        "jsonb_array_elements(definition -> 'stages') AS stage "
        "WHERE id = :v AND stage ->> 'key' = 'initial_eval'",
        v=jobs_a.deped_version_id,
    )
    assert row.user_id == org_users[("a", "hr_admin")].user_id
    assert row.kind == "stage_reminder"
    assert row.title == f"Ann is still in {stage.name}"
    assert row.body.endswith(": waiting for 3 days")
    assert row.link == f"/jobs/{jobs_a.deped_job_id}/applications/{application_id}"


async def test_empty_allowed_roles_notifies_every_mover_in_scope(
    jobs_a: SeededJobs, org_users: OrgUsers, owner_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    """Without stage roles everyone who may move the application is reminded, nobody else."""
    _, job_id = await queue_reminder(owner_engine, app_engine, jobs_a, "assessment")
    await make_due(owner_engine, jobs_a.org_id, job_id)
    await make_worker(app_engine).drain()
    reminded = {row.user_id for row in await notifications_of(owner_engine, jobs_a.org_id)}
    movers = ("owner", "hr_admin", "recruiter", "hiring_manager")
    assert reminded == {org_users[("a", role)].user_id for role in movers}


async def test_stale_reminder_is_a_noop(
    jobs_a: SeededJobs, org_users: OrgUsers, owner_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    """The application moved on, so nobody is reminded."""
    application_id, job_id = await queue_reminder(owner_engine, app_engine, jobs_a, "assessment")
    await enter_stage(owner_engine, jobs_a.org_id, application_id, "ranking")
    await make_due(owner_engine, jobs_a.org_id, job_id)
    await make_worker(app_engine).drain()
    await assert_stale(owner_engine, jobs_a.org_id, job_id)


async def test_reminder_is_stale_after_leaving_and_reentering(
    jobs_a: SeededJobs, org_users: OrgUsers, owner_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    """Back in the same stage through a later transition: the old reminder no longer counts."""
    application_id, job_id = await queue_reminder(owner_engine, app_engine, jobs_a, "assessment")
    await enter_stage(owner_engine, jobs_a.org_id, application_id, "ranking")
    await enter_stage(owner_engine, jobs_a.org_id, application_id, "assessment")
    await make_due(owner_engine, jobs_a.org_id, job_id)
    await make_worker(app_engine).drain()
    await assert_stale(owner_engine, jobs_a.org_id, job_id)


async def test_latest_transition_ignores_the_at_column(
    jobs_a: SeededJobs, owner_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    """`at` is the transaction start: a move that waited on the lock may carry an earlier one."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    (newest,) = await owner_sql(
        owner_engine,
        jobs_a.org_id,
        "INSERT INTO stage_transitions (org_id, application_id, to_stage, at) "
        "VALUES (:o, :a, 'initial_eval', now() - interval '1 hour') RETURNING id",
        o=jobs_a.org_id,
        a=application_id,
    )
    async with session_factory_for(app_engine)() as session, session.begin():
        await set_org_context(session, jobs_a.org_id)
        latest = await transitions_repository.get_latest_transition_id(session, application_id)
    assert latest == newest.id
