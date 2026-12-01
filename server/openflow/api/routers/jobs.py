"""Job endpoints: list, create, read, update and replace the hiring team."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from openflow.core.authz import Principal, require
from openflow.core.db import DbSession
from openflow.schemas.board import BoardOut
from openflow.schemas.jobs import JobCreate, JobDetailOut, JobOut, JobUpdate, TeamIn, TeamOut
from openflow.services import board as board_service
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


@router.get("/{job_id}/board")
async def get_job_board(
    job_id: UUID,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("application.view"))],
) -> BoardOut:
    """The job's pipeline columns with the applications inside the caller's scope."""
    return await board_service.get_board(session, principal, job_id)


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
