"""Transactional outbox: on_enter actions become background_jobs rows in the move transaction."""

from datetime import timedelta
from typing import Any
from uuid import UUID

import httpx
import psycopg
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.config import Settings
from openflow.core.db import session_factory_for, set_org_context
from openflow.engine.definition import StageDefinition
from openflow.services import outbox
from tests.conftest import LoginAs, SeededJobs, seed_application


async def post_move(
    client: httpx.AsyncClient, application_id: UUID, to_stage: str, version: int = 1, **extra: Any
) -> httpx.Response:
    """POST a move request."""
    return await client.post(
        f"/api/applications/{application_id}/moves",
        json={"to_stage": to_stage, "expected_version": version, **extra},
    )


async def fetch_rows(owner_engine: AsyncEngine, org_id: UUID, sql: str, **params: Any) -> list[Any]:
    """Run a read query as the owner inside the org context and return all rows."""
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_id)}
        )
        return list((await connection.execute(text(sql), params)).all())


async def jobs_of(owner_engine: AsyncEngine, org_id: UUID, application_id: UUID) -> list[Any]:
    """The application's background_jobs rows, oldest first."""
    return await fetch_rows(
        owner_engine,
        org_id,
        "SELECT * FROM background_jobs WHERE application_id = :a ORDER BY created_at, id",
        a=application_id,
    )


async def test_move_to_stage_with_actions_enqueues_one_job_per_action(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """Entering initial_eval queues the acknowledgement email keyed by transition and index."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    client = await login_as("hr_admin")
    response = await post_move(client, application_id, "initial_eval")
    assert response.status_code == 200, response.text
    transitions = await fetch_rows(
        owner_engine,
        jobs_a.org_id,
        "SELECT id FROM stage_transitions WHERE application_id = :a AND to_stage = 'initial_eval'",
        a=application_id,
    )
    jobs = await jobs_of(owner_engine, jobs_a.org_id, application_id)
    assert len(jobs) == 1
    job = jobs[0]
    assert job.kind == "send_email"
    assert job.idempotency_key == f"{transitions[0].id}:0"
    assert job.status == "queued"
    assert job.application_id == application_id
    assert job.source_transition_id == transitions[0].id
    assert job.payload["action"] == {"type": "send_email", "template": "acknowledgement"}


async def test_move_to_stage_without_actions_enqueues_nothing(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A move into a system stage (no definition stage, no actions) queues nothing."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    client = await login_as("hr_admin")
    response = await post_move(client, application_id, "not_selected", reason="not a fit")
    assert response.status_code == 200, response.text
    assert await jobs_of(owner_engine, jobs_a.org_id, application_id) == []


async def test_failed_move_enqueues_nothing(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A version conflict, a disallowed target and a failed gate all leave zero job rows."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    client = await login_as("hr_admin")
    conflict = await post_move(client, application_id, "initial_eval", version=9)
    assert conflict.status_code == 409
    disallowed = await post_move(client, application_id, "assessment")
    assert disallowed.status_code == 422
    assert disallowed.json()["error"]["code"] == "move.transition_not_allowed"
    # initial_eval has no submissions, so its exit gate to assessment fails.
    gated_id, _ = await seed_application(owner_engine, jobs_a, "initial_eval")
    gate_failed = await post_move(client, gated_id, "assessment")
    assert gate_failed.status_code == 422
    assert gate_failed.json()["error"]["code"] == "move.gate_failed"
    assert await jobs_of(owner_engine, jobs_a.org_id, application_id) == []
    assert await jobs_of(owner_engine, jobs_a.org_id, gated_id) == []


async def test_remind_after_days_sets_run_at_in_future(
    jobs_a: SeededJobs, owner_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    """remind_after_days(3) is delayed by three days on the database clock."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    transition = (
        await fetch_rows(
            owner_engine,
            jobs_a.org_id,
            "SELECT id FROM stage_transitions WHERE application_id = :a",
            a=application_id,
        )
    )[0]
    stage = StageDefinition.model_validate(
        {
            "key": "initial_eval",
            "name": "Initial",
            "milestone": "screening",
            "form_key": None,
            "gate": None,
            "transitions": [],
            "allowed_roles": [],
            "on_enter": [{"type": "remind_after_days", "days": 3}],
        }
    )
    async with session_factory_for(app_engine)() as session, session.begin():
        await set_org_context(session, jobs_a.org_id)
        job_ids = await outbox.enqueue_stage_actions(
            session,
            org_id=jobs_a.org_id,
            application_id=application_id,
            transition_id=transition.id,
            stage=stage,
        )
    assert len(job_ids) == 1
    job = (await jobs_of(owner_engine, jobs_a.org_id, application_id))[0]
    assert timedelta(days=3) <= job.run_at - job.created_at <= timedelta(days=3, seconds=5)


async def test_enqueue_notifies_channel(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine, test_settings: Settings
) -> None:
    """After the move commits, a LISTENing connection receives one notification."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    client = await login_as("hr_admin")
    url = (
        make_url(test_settings.database_url)
        .set(drivername="postgresql")
        .render_as_string(hide_password=False)
    )
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as listener:
        await listener.execute(f"LISTEN {outbox.NOTIFY_CHANNEL}")
        response = await post_move(client, application_id, "initial_eval")
        assert response.status_code == 200, response.text
        received = [n async for n in listener.notifies(timeout=2, stop_after=1)]
    assert len(received) == 1
    assert received[0].channel == outbox.NOTIFY_CHANNEL


async def test_move_audit_lists_job_ids(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """The move's audit entry carries the ids of the jobs it queued."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    client = await login_as("hr_admin")
    response = await post_move(client, application_id, "initial_eval")
    assert response.status_code == 200, response.text
    jobs = await jobs_of(owner_engine, jobs_a.org_id, application_id)
    audit_rows = await fetch_rows(
        owner_engine,
        jobs_a.org_id,
        "SELECT data FROM audit_log WHERE entity_id = :a AND action = 'application.move'",
        a=application_id,
    )
    assert audit_rows[0].data["job_ids"] == [str(job.id) for job in jobs]
