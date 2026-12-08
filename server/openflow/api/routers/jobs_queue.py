"""Ops endpoints for the background job queue: list, inspect and retry dead jobs."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime

from openflow.core.authz import Principal, require
from openflow.core.db import DbSession
from openflow.schemas.jobs_queue import (
    JobDetailOut,
    JobListOut,
    JobOut,
    JobQueueKind,
    JobQueueStatus,
)
from openflow.services import jobs_queue as jobs_queue_service

router = APIRouter(prefix="/jobs-queue", tags=["jobs-queue"])


@router.get("")
async def list_jobs_queue(
    session: DbSession,
    principal: Annotated[Principal, Depends(require("jobs.view"))],
    status: JobQueueStatus | None = None,
    kind: JobQueueKind | None = None,
    code: str | None = None,
    application_id: UUID | None = None,
    created_from: AwareDatetime | None = None,
    created_to: AwareDatetime | None = None,
    before: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> JobListOut:
    """Filtered keyset page of jobs, newest first, with per-status counts.

    created_from and created_to must carry a timezone and are both inclusive.
    """
    return await jobs_queue_service.list_jobs(
        session,
        status=status,
        kind=kind,
        code=code,
        application_id=application_id,
        created_from=created_from,
        created_to=created_to,
        before=before,
        limit=limit,
    )


@router.get("/{job_id}")
async def get_job_queue_entry(
    job_id: UUID,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("jobs.view"))],
) -> JobDetailOut:
    """One job with its attempts."""
    return await jobs_queue_service.get_job(session, job_id)


@router.post("/{job_id}/retry")
async def retry_job_queue_entry(
    job_id: UUID,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("jobs.retry"))],
) -> JobOut:
    """Requeue a dead job and raise its max_attempts by 3."""
    return await jobs_queue_service.retry_job(session, principal, job_id)
