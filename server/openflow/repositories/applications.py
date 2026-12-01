"""Application queries (tenant context must be set)."""

from uuid import UUID

from sqlalchemy import insert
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
