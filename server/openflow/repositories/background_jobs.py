"""Background job queries (outbox writes; tenant context must be set)."""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, RowMapping, func, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.application import Application
from openflow.models.background_job import BackgroundJob, BackgroundJobAttempt

# Channel workers LISTEN on.
NOTIFY_CHANNEL = "openflow_jobs"


async def insert_job(
    session: AsyncSession,
    *,
    org_id: UUID,
    kind: str,
    payload: dict[str, Any],
    idempotency_key: str,
    application_id: UUID | None,
    source_transition_id: UUID | None,
    delay: timedelta | None = None,
) -> UUID:
    """Insert one queued job; run_at is the database clock plus the delay."""
    # The delay is added in SQL so the schedule never depends on the app server's clock.
    run_at = func.now() + (delay if delay is not None else timedelta(0))
    result = await session.execute(
        postgres_insert(BackgroundJob)
        .values(
            org_id=org_id,
            kind=kind,
            payload=payload,
            idempotency_key=idempotency_key,
            application_id=application_id,
            source_transition_id=source_transition_id,
            run_at=run_at,
        )
        .returning(BackgroundJob.id)
    )
    return result.scalar_one()


async def notify_new_jobs(session: AsyncSession) -> None:
    """Wake listening workers; delivered only when the surrounding transaction commits."""
    await session.execute(select(func.pg_notify(NOTIFY_CHANNEL, "")))


# Columns the ops API exposes (never the payload or idempotency key).
JOB_COLUMNS = (
    BackgroundJob.id,
    BackgroundJob.kind,
    BackgroundJob.status,
    BackgroundJob.attempts,
    BackgroundJob.max_attempts,
    BackgroundJob.run_at,
    BackgroundJob.locked_until,
    BackgroundJob.application_id,
    # The application's posting id; RLS scopes the subquery to the caller's org.
    select(Application.job_id)
    .where(Application.id == BackgroundJob.application_id)
    .scalar_subquery()
    .label("job_id"),
    BackgroundJob.source_transition_id,
    BackgroundJob.last_error,
    BackgroundJob.created_at,
    BackgroundJob.updated_at,
    BackgroundJob.finished_at,
)
# Every status the CHECK constraint allows, so counts can be zero-filled.
ALL_STATUSES = ("queued", "running", "succeeded", "dead", "cancelled")
# Extra attempts a manual retry grants.
RETRY_EXTRA_ATTEMPTS = 3


def filter_conditions(
    *,
    kind: str | None,
    code: str | None,
    application_id: UUID | None,
    created_from: datetime | None,
    created_to: datetime | None,
) -> list[ColumnElement[bool]]:
    """WHERE parts shared by the list and the counts (everything except status and paging)."""
    conditions: list[ColumnElement[bool]] = []
    # Each optional filter adds one parameterized condition.
    if kind is not None:
        conditions.append(BackgroundJob.kind == kind)
    if code is not None:
        conditions.append(BackgroundJob.last_error["code"].astext == code)
    if application_id is not None:
        conditions.append(BackgroundJob.application_id == application_id)
    if created_from is not None:
        conditions.append(BackgroundJob.created_at >= created_from)
    if created_to is not None:
        conditions.append(BackgroundJob.created_at <= created_to)
    return conditions


async def list_jobs(
    session: AsyncSession,
    *,
    conditions: list[ColumnElement[bool]],
    status: str | None,
    before: UUID | None,
    limit: int,
) -> list[RowMapping]:
    """One keyset page, newest first (uuidv7 ids sort by creation time)."""
    statement = select(*JOB_COLUMNS).where(*conditions)
    if status is not None:
        statement = statement.where(BackgroundJob.status == status)
    if before is not None:
        statement = statement.where(BackgroundJob.id < before)
    result = await session.execute(statement.order_by(BackgroundJob.id.desc()).limit(limit))
    return list(result.mappings().all())


async def count_by_status(
    session: AsyncSession, conditions: list[ColumnElement[bool]]
) -> dict[str, int]:
    """Job counts per status under the shared filters, zero-filled for every status."""
    result = await session.execute(
        select(BackgroundJob.status, func.count()).where(*conditions).group_by(BackgroundJob.status)
    )
    counts: dict[str, int] = dict.fromkeys(ALL_STATUSES, 0)
    # Fill in the statuses that have rows.
    for status, total in result.all():
        counts[status] = total
    return counts


async def get_job(session: AsyncSession, job_id: UUID) -> RowMapping | None:
    """One visible job (RLS hides other orgs), or None."""
    result = await session.execute(select(*JOB_COLUMNS).where(BackgroundJob.id == job_id))
    return result.mappings().first()


async def list_attempts(session: AsyncSession, job_id: UUID) -> list[BackgroundJobAttempt]:
    """The job's attempts, oldest first."""
    result = await session.execute(
        select(BackgroundJobAttempt)
        .where(BackgroundJobAttempt.job_id == job_id)
        .order_by(BackgroundJobAttempt.attempt, BackgroundJobAttempt.id)
    )
    return list(result.scalars())


async def requeue_dead_job(session: AsyncSession, job_id: UUID) -> RowMapping | None:
    """Atomically requeue a dead job (max_attempts += 3); None if not dead or not visible."""
    result = await session.execute(
        update(BackgroundJob)
        .where(BackgroundJob.id == job_id, BackgroundJob.status == "dead")
        .values(
            status="queued",
            run_at=func.now(),
            max_attempts=BackgroundJob.max_attempts + RETRY_EXTRA_ATTEMPTS,
            locked_by=None,
            locked_until=None,
            finished_at=None,
            updated_at=func.now(),
        )
        .returning(*JOB_COLUMNS)
    )
    return result.mappings().first()
