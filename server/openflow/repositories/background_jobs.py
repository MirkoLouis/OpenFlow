"""Background job queries (outbox writes; tenant context must be set)."""

from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.background_job import BackgroundJob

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
