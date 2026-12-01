"""Application queries (tenant context must be set)."""

from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.application import Application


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
