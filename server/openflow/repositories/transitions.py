"""Stage transition queries (append-only table; tenant context must be set)."""

from uuid import UUID

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.application import StageTransition


async def insert_transition(
    session: AsyncSession,
    *,
    org_id: UUID,
    application_id: UUID,
    from_stage: str | None,
    to_stage: str,
    actor_id: UUID | None,
    reason: str | None = None,
    gate_overridden: bool = False,
) -> None:
    """Append one transition row (from_stage is None for the initial entry)."""
    await session.execute(
        insert(StageTransition).values(
            org_id=org_id,
            application_id=application_id,
            from_stage=from_stage,
            to_stage=to_stage,
            actor_id=actor_id,
            reason=reason,
            gate_overridden=gate_overridden,
        )
    )
