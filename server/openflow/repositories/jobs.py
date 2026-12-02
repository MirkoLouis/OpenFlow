"""Job and job team queries (tenant context must be set)."""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnExpressionArgument, delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.job import Job, JobTeamMember
from openflow.models.user import User


async def list_jobs(
    session: AsyncSession, scope_clause: ColumnExpressionArgument[bool]
) -> Sequence[Job]:
    """Jobs matching the scope clause, newest first."""
    result = await session.execute(
        select(Job).where(scope_clause).order_by(Job.created_at.desc(), Job.id.desc())
    )
    return result.scalars().all()


async def get_job(
    session: AsyncSession, job_id: UUID, *, for_update: bool = False, for_share: bool = False
) -> Job | None:
    """The job if RLS shows it; for_update / for_share lock the row until the transaction ends."""
    statement = select(Job).where(Job.id == job_id).execution_options(populate_existing=True)
    if for_update:
        statement = statement.with_for_update()
    # A shared lock blocks a concurrent status update but lets other readers through.
    elif for_share:
        statement = statement.with_for_update(read=True)
    return (await session.execute(statement)).scalar_one_or_none()


async def insert_job(session: AsyncSession, values: dict[str, Any]) -> Job:
    """Insert a job and return the stored row."""
    result = await session.execute(insert(Job).values(**values).returning(Job))
    return result.scalar_one()


async def update_job(session: AsyncSession, job_id: UUID, values: dict[str, Any]) -> Job:
    """Apply the column values to the job and return the stored row."""
    result = await session.execute(
        update(Job)
        .where(Job.id == job_id)
        .values(**values)
        .returning(Job)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one()


async def list_team_user_ids(session: AsyncSession, job_id: UUID) -> list[UUID]:
    """User ids on the job's team, in a stable order."""
    result = await session.execute(
        select(JobTeamMember.user_id)
        .where(JobTeamMember.job_id == job_id)
        .order_by(JobTeamMember.user_id)
    )
    return list(result.scalars())


async def replace_team(
    session: AsyncSession, *, org_id: UUID, job_id: UUID, user_ids: Sequence[UUID]
) -> None:
    """Make the given users the job's whole team."""
    await session.execute(delete(JobTeamMember).where(JobTeamMember.job_id == job_id))
    # Nothing to insert for an emptied team.
    if not user_ids:
        return
    await session.execute(
        insert(JobTeamMember),
        [{"org_id": org_id, "job_id": job_id, "user_id": user_id} for user_id in user_ids],
    )


async def existing_user_ids(session: AsyncSession, user_ids: Sequence[UUID]) -> set[UUID]:
    """The subset of the ids that are users of the current org (RLS hides other orgs)."""
    result = await session.execute(select(User.id).where(User.id.in_(user_ids)))
    return set(result.scalars())
