"""Ops reads and the dead-job retry for the background job queue."""

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit, error_catalog
from openflow.core.authz import Principal
from openflow.core.errors import AppError
from openflow.repositories import background_jobs as repository
from openflow.schemas.jobs_queue import JobAttemptOut, JobDetailOut, JobListOut, JobOut


def not_found() -> AppError:
    """The answer for a job that is missing or belongs to another org."""
    return AppError(error_catalog.RESOURCE_NOT_FOUND, "Job not found")


async def list_jobs(
    session: AsyncSession,
    *,
    status: str | None,
    kind: str | None,
    code: str | None,
    application_id: UUID | None,
    created_from: datetime | None,
    created_to: datetime | None,
    before: UUID | None,
    limit: int,
) -> JobListOut:
    """A page of jobs plus per-status counts (counts ignore the status filter)."""
    conditions = repository.filter_conditions(
        kind=kind,
        code=code,
        application_id=application_id,
        created_from=created_from,
        created_to=created_to,
    )
    rows = await repository.list_jobs(
        session, conditions=conditions, status=status, before=before, limit=limit
    )
    items = [JobOut.model_validate(dict(row)) for row in rows]
    # A full page may have more rows behind it; a short page is the end.
    next_before = items[-1].id if len(items) == limit else None
    counts = await repository.count_by_status(session, conditions)
    return JobListOut(items=items, next_before=next_before, counts=counts)


async def get_job(session: AsyncSession, job_id: UUID) -> JobDetailOut:
    """One job with its attempts; other orgs' jobs are not found."""
    row = await repository.get_job(session, job_id)
    if row is None:
        raise not_found()
    attempts = await repository.list_attempts(session, job_id)
    return JobDetailOut(
        job=JobOut.model_validate(dict(row)),
        attempts=[JobAttemptOut.model_validate(attempt) for attempt in attempts],
    )


async def retry_job(session: AsyncSession, principal: Principal, job_id: UUID) -> JobOut:
    """Requeue a dead job with three more attempts, audit it and wake the workers."""
    row = await repository.requeue_dead_job(session, job_id)
    # No row: either not dead (409) or not visible (404); probe which.
    if row is None:
        if await repository.get_job(session, job_id) is None:
            raise not_found()
        raise AppError(error_catalog.BACKGROUND_JOB_NOT_DEAD, details={"job_id": str(job_id)})
    job = JobOut.model_validate(dict(row))
    await audit.record(
        session,
        org_id=principal.org_id,
        actor_id=principal.user_id,
        action="background_job.retry",
        entity_type="background_job",
        entity_id=job_id,
        data={"max_attempts": job.max_attempts},
    )
    await repository.notify_new_jobs(session)
    return job
