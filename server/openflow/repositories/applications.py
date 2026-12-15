"""Application queries (tenant context must be set)."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.application import Application, StageTransition
from openflow.models.candidate import Candidate
from openflow.models.job import Job
from openflow.models.org import Org


async def insert_application(
    session: AsyncSession,
    *,
    org_id: UUID,
    job_id: UUID,
    candidate_id: UUID,
    pipeline_version_id: UUID,
    stage_key: str,
    created_by: UUID,
) -> Application:
    """Insert an application at version 1 in the given stage and return the stored row."""
    result = await session.execute(
        insert(Application)
        .values(
            org_id=org_id,
            job_id=job_id,
            candidate_id=candidate_id,
            pipeline_version_id=pipeline_version_id,
            current_stage_key=stage_key,
            version=1,
            created_by=created_by,
        )
        .returning(Application)
    )
    return result.scalar_one()


async def get_application_for_update(
    session: AsyncSession, application_id: UUID
) -> Application | None:
    """Lock and return the application row (None when missing or hidden by RLS)."""
    result = await session.execute(
        select(Application).where(Application.id == application_id).with_for_update()
    )
    return result.scalar_one_or_none()


async def get_application(session: AsyncSession, application_id: UUID) -> Application | None:
    """Return the application (None when missing or hidden by RLS)."""
    result = await session.execute(select(Application).where(Application.id == application_id))
    return result.scalar_one_or_none()


async def advance_application(
    session: AsyncSession, application_id: UUID, *, to_stage: str, new_version: int
) -> None:
    """Set the stage and the bumped version, and refresh updated_at (row already locked)."""
    await session.execute(
        update(Application)
        .where(Application.id == application_id)
        .values(current_stage_key=to_stage, version=new_version, updated_at=func.now())
    )


async def list_board_rows(
    session: AsyncSession, job_id: UUID, scope_clause: ColumnElement[bool]
) -> list[tuple[UUID, str, str, int, datetime]]:
    """(id, candidate name, stage, version, entered stage at) of the job's applications.

    One query: the entry time is the latest transition `at`, taken by a correlated subquery.
    """
    entered_at = (
        select(func.max(StageTransition.at))
        .where(StageTransition.application_id == Application.id)
        .scalar_subquery()
    )
    result = await session.execute(
        select(
            Application.id,
            Candidate.full_name,
            Application.current_stage_key,
            Application.version,
            func.coalesce(entered_at, Application.created_at),
        )
        .join(Candidate, Candidate.id == Application.candidate_id)
        .where(Application.job_id == job_id, scope_clause)
        .order_by(Application.created_at, Application.id)
    )
    return [(row[0], row[1], row[2], row[3], row[4]) for row in result.all()]


@dataclass(frozen=True)
class EmailSubject:
    """The application, candidate, job and org values an action's output is built from."""

    pipeline_version_id: UUID
    candidate_full_name: str
    candidate_email: str | None
    job_title: str
    job_department: str | None
    org_name: str
    job_id: UUID


async def get_email_subject(session: AsyncSession, application_id: UUID) -> EmailSubject | None:
    """Join the application with its candidate, job and org (None when missing or hidden)."""
    result = await session.execute(
        select(
            Application.pipeline_version_id,
            Candidate.full_name,
            Candidate.email,
            Job.title,
            Job.department,
            Org.name,
            Job.id,
        )
        .join(Candidate, Candidate.id == Application.candidate_id)
        .join(Job, Job.id == Application.job_id)
        .join(Org, Org.id == Application.org_id)
        .where(Application.id == application_id)
    )
    row = result.one_or_none()
    # Missing or hidden by RLS.
    if row is None:
        return None
    return EmailSubject(*row)
