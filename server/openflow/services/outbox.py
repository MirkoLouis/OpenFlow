"""Transactional outbox: turn a stage's on_enter actions into background jobs."""

from datetime import timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.engine.definition import OnEnterAction, StageDefinition
from openflow.repositories import background_jobs as background_jobs_repository
from openflow.repositories.background_jobs import NOTIFY_CHANNEL

# Re-exported so listeners import the channel name from the service layer.
__all__ = ["NOTIFY_CHANNEL", "action_delay", "enqueue_stage_actions", "idempotency_key"]


def idempotency_key(transition_id: UUID, action_index: int) -> str:
    """Stable key of one action of one transition, so a retried enqueue cannot duplicate it."""
    return f"{transition_id}:{action_index}"


def action_delay(action: OnEnterAction) -> timedelta | None:
    """The delay before the action runs (only remind_after_days is delayed)."""
    if action.type == "remind_after_days":
        return timedelta(days=action.days)
    return None


async def enqueue_stage_actions(
    session: AsyncSession,
    *,
    org_id: UUID,
    application_id: UUID,
    transition_id: UUID,
    stage: StageDefinition | None,
) -> list[UUID]:
    """Insert one job per on_enter action and notify once; return the new job ids."""
    # System stages and stages without actions queue nothing.
    if stage is None or not stage.on_enter:
        return []
    job_ids: list[UUID] = []
    # One job per action, in definition order.
    for index, action in enumerate(stage.on_enter):
        job_id = await background_jobs_repository.insert_job(
            session,
            org_id=org_id,
            kind=action.type,
            payload={"action": action.model_dump(mode="json")},
            idempotency_key=idempotency_key(transition_id, index),
            application_id=application_id,
            source_transition_id=transition_id,
            delay=action_delay(action),
        )
        job_ids.append(job_id)
    await background_jobs_repository.notify_new_jobs(session)
    return job_ids
