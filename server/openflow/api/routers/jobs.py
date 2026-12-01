"""Job endpoints: list, create, read, update and replace the hiring team."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from openflow.core.authz import Principal, require
from openflow.core.db import DbSession
from openflow.schemas.jobs import JobCreate, JobDetailOut, JobOut, JobUpdate, TeamIn, TeamOut
from openflow.services import jobs as jobs_service

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("")
async def list_jobs(
    session: DbSession, principal: Annotated[Principal, Depends(require("job.view"))]
) -> list[JobOut]:
    """Jobs inside the caller's job.view scope."""
    return await jobs_service.list_jobs(session, principal)


@router.post("", status_code=201)
async def create_job(
    body: JobCreate,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("job.create"))],
) -> JobOut:
    """Create a draft job on a published pipeline version."""
    return await jobs_service.create_job(session, principal, body)


@router.get("/{job_id}")
async def get_job(
    job_id: UUID,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("job.view"))],
) -> JobDetailOut:
    """One job with its team."""
    return await jobs_service.get_job(session, principal, job_id)


@router.patch("/{job_id}")
async def update_job(
    job_id: UUID,
    body: JobUpdate,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("job.edit"))],
) -> JobOut:
    """Edit a job; changing status additionally needs job.close_reopen."""
    return await jobs_service.update_job(session, principal, job_id, body)


@router.put("/{job_id}/team")
async def replace_team(
    job_id: UUID,
    body: TeamIn,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("job.manage_team"))],
) -> TeamOut:
    """Replace the job's hiring team."""
    return await jobs_service.replace_team(session, principal, job_id, body.user_ids)
