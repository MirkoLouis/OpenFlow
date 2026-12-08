"""Worker-side job queries: definer claim calls, fenced state updates and attempt rows.

The claim, extend and release functions run across orgs (no tenant context needed); every
other function here needs the job's org bound on the session first.
"""

import json
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Row, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.background_job import BackgroundJob


async def claim_jobs(
    session: AsyncSession, worker_id: str, kinds: Sequence[str], limit: int, lease: timedelta
) -> list[Row[Any]]:
    """Lease up to `limit` due jobs of the given kinds; rows carry `id` and `org_id`."""
    result = await session.execute(
        text(
            "SELECT id, org_id FROM background_jobs_claim("
            "CAST(:worker AS text), CAST(:kinds AS text[]), CAST(:limit AS int), "
            "CAST(:lease AS interval))"
        ),
        {"worker": worker_id, "kinds": list(kinds), "limit": limit, "lease": lease},
    )
    return list(result.all())


async def extend_leases(
    session: AsyncSession, worker_id: str, job_ids: Sequence[UUID], lease: timedelta
) -> list[UUID]:
    """Push the lease of the worker's own running jobs; returns the ids that were extended."""
    result = await session.execute(
        text(
            "SELECT background_jobs_extend_lease("
            "CAST(:worker AS text), CAST(:ids AS uuid[]), CAST(:lease AS interval))"
        ),
        {"worker": worker_id, "ids": [str(job_id) for job_id in job_ids], "lease": lease},
    )
    return [row[0] for row in result.all()]


async def release_jobs(
    session: AsyncSession, worker_id: str, job_ids: Sequence[UUID]
) -> list[UUID]:
    """Hand the worker's own running jobs back to the queue; returns the ids released."""
    result = await session.execute(
        text("SELECT background_jobs_release(CAST(:worker AS text), CAST(:ids AS uuid[]))"),
        {"worker": worker_id, "ids": [str(job_id) for job_id in job_ids]},
    )
    return [row[0] for row in result.all()]


async def load_running_job(
    session: AsyncSession, job_id: UUID, worker_id: str
) -> BackgroundJob | None:
    """The job if it is still running under this worker's lease, else None."""
    result = await session.execute(
        select(BackgroundJob).where(
            BackgroundJob.id == job_id,
            BackgroundJob.status == "running",
            BackgroundJob.locked_by == worker_id,
        )
    )
    return result.scalar_one_or_none()


async def mark_succeeded(
    session: AsyncSession, job_id: UUID, worker_id: str, attempts: int
) -> bool:
    """Fenced on worker and attempt: finish the job; False when this attempt lost it."""
    result = await session.execute(
        text(
            "UPDATE background_jobs SET status = 'succeeded', finished_at = now(), "
            "locked_by = NULL, locked_until = NULL, last_error = NULL "
            "WHERE id = :id AND status = 'running' AND locked_by = :worker "
            "AND attempts = :attempts RETURNING id"
        ),
        {"id": job_id, "worker": worker_id, "attempts": attempts},
    )
    return result.first() is not None


async def requeue_failed(
    session: AsyncSession,
    job_id: UUID,
    worker_id: str,
    attempts: int,
    error: dict[str, Any],
    delay_seconds: float,
) -> bool:
    """Fenced: queue the job again after the delay, keeping the error; False when lease lost."""
    result = await session.execute(
        text(
            "UPDATE background_jobs SET status = 'queued', "
            "run_at = now() + make_interval(secs => CAST(:delay AS double precision)), "
            "last_error = CAST(:error AS jsonb), locked_by = NULL, locked_until = NULL "
            "WHERE id = :id AND status = 'running' AND locked_by = :worker "
            "AND attempts = :attempts RETURNING id"
        ),
        {
            "id": job_id,
            "worker": worker_id,
            "attempts": attempts,
            "delay": delay_seconds,
            "error": json.dumps(error),
        },
    )
    return result.first() is not None


async def mark_dead(
    session: AsyncSession, job_id: UUID, worker_id: str, attempts: int, error: dict[str, Any]
) -> bool:
    """Fenced: dead-letter the job with its last error; False when the lease was lost."""
    result = await session.execute(
        text(
            "UPDATE background_jobs SET status = 'dead', finished_at = now(), "
            "last_error = CAST(:error AS jsonb), locked_by = NULL, locked_until = NULL "
            "WHERE id = :id AND status = 'running' AND locked_by = :worker "
            "AND attempts = :attempts RETURNING id"
        ),
        {"id": job_id, "worker": worker_id, "attempts": attempts, "error": json.dumps(error)},
    )
    return result.first() is not None


async def insert_attempt(
    session: AsyncSession,
    *,
    job: BackgroundJob,
    worker_id: str,
    outcome: str,
    started_at: datetime,
    error: dict[str, Any] | None,
) -> None:
    """Append the attempt row; it ends now and started when the claim stamped the job."""
    await session.execute(
        text(
            "INSERT INTO background_job_attempts "
            "(org_id, job_id, attempt, started_at, finished_at, outcome, error, worker_id) "
            "VALUES (:org_id, :job_id, :attempt, :started_at, now(), :outcome, "
            "CAST(:error AS jsonb), :worker)"
        ),
        {
            "org_id": job.org_id,
            "job_id": job.id,
            "attempt": job.attempts,
            "started_at": started_at,
            "outcome": outcome,
            "error": None if error is None else json.dumps(error),
            "worker": worker_id,
        },
    )
