"""The shared template context: variables for rendering and loading from a job's context."""

from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.actions.context import TemplateContext, load_template_context
from openflow.core.db import session_factory_for, set_org_context
from openflow.core.errors import AppError
from openflow.engine.seeds import load_seed_pipelines
from openflow.worker.handlers import JobContext
from tests.actions.test_send_email import CANDIDATE_ADDRESS, move_to_initial_eval
from tests.conftest import LoginAs, SeededJobs
from tests.test_outbox import jobs_of

SAMPLE_ADDRESS = "ada@c.test"


def make_job_context(
    org_id: UUID, application_id: UUID | None, source_transition_id: UUID | None
) -> JobContext:
    """A job context for a send_email-like job on the application."""
    return JobContext(
        job_id=UUID("00000000-0000-7000-8000-0000000000aa"),
        org_id=org_id,
        kind="send_email",
        payload={},
        idempotency_key="key",
        attempt=1,
        application_id=application_id,
        source_transition_id=source_transition_id,
    )


def test_context_variables_exclude_email() -> None:
    """The template variables carry the display values but never the candidate address."""
    context = TemplateContext(
        candidate_full_name="Ada Lovelace",
        candidate_email=SAMPLE_ADDRESS,
        job_title="Teacher I",
        job_department="Math",
        org_name="Acme School",
        stage_name="Screening",
        application_id=UUID("00000000-0000-7000-8000-000000000001"),
        pipeline_version_id=UUID("00000000-0000-7000-8000-000000000002"),
    )
    variables = context.as_template_variables()
    assert variables["candidate"] == {"full_name": "Ada Lovelace"}
    assert variables["stage"] == {"name": "Screening"}
    assert variables["application"] == {"id": "00000000-0000-7000-8000-000000000001"}
    assert SAMPLE_ADDRESS not in str(variables)


async def test_context_stage_name_from_source_transition(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    """A DepEd move into initial_eval loads that stage's name from the seed definition."""
    application_id, _ = await move_to_initial_eval(login_as, jobs_a, owner_engine)
    (job,) = await jobs_of(owner_engine, jobs_a.org_id, application_id)
    # The expected name comes from the loaded DepEd seed, not a hard-coded string.
    deped = next(seed for seed in load_seed_pipelines() if seed.slug == "deped_teacher_1")
    expected = next(s.name for s in deped.definition.stages if s.key == "initial_eval")
    async with session_factory_for(app_engine)() as session, session.begin():
        await set_org_context(session, jobs_a.org_id)
        loaded = await load_template_context(
            session, make_job_context(jobs_a.org_id, application_id, job.source_transition_id)
        )
    assert loaded.stage_name == expected
    assert loaded.application_id == application_id
    assert loaded.pipeline_version_id == jobs_a.deped_version_id
    assert loaded.candidate_email == CANDIDATE_ADDRESS


async def test_context_missing_application_or_transition_is_not_found(
    jobs_a: SeededJobs, app_engine: AsyncEngine
) -> None:
    """No application id, or no source transition, is resource.not_found."""
    async with session_factory_for(app_engine)() as session, session.begin():
        await set_org_context(session, jobs_a.org_id)
        with pytest.raises(AppError) as missing_application:
            await load_template_context(session, make_job_context(jobs_a.org_id, None, None))
    assert missing_application.value.code == "resource.not_found"
