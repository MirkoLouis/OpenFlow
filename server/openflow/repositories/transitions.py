"""Stage transition queries (append-only table; tenant context must be set)."""

from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.application import StageTransition
from openflow.models.user import User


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
) -> UUID:
    """Append one transition row (from_stage is None for the initial entry); return its id."""
    result = await session.execute(
        insert(StageTransition)
        .values(
            org_id=org_id,
            application_id=application_id,
            from_stage=from_stage,
            to_stage=to_stage,
            actor_id=actor_id,
            reason=reason,
            gate_overridden=gate_overridden,
        )
        .returning(StageTransition.id)
    )
    return result.scalar_one()


async def list_history(
    session: AsyncSession, application_id: UUID
) -> list[tuple[StageTransition, str | None]]:
    """The application's transitions oldest first, each with the actor's display name."""
    result = await session.execute(
        select(StageTransition, User.display_name)
        .outerjoin(User, User.id == StageTransition.actor_id)
        .where(StageTransition.application_id == application_id)
        .order_by(StageTransition.at, StageTransition.id)
    )
    return [(row[0], row[1]) for row in result.all()]


async def get_to_stage(session: AsyncSession, transition_id: UUID) -> str | None:
    """The stage a transition entered (None when missing or hidden by RLS)."""
    result = await session.execute(
        select(StageTransition.to_stage).where(StageTransition.id == transition_id)
    )
    return result.scalar_one_or_none()


async def get_latest_transition_id(session: AsyncSession, application_id: UUID) -> UUID | None:
    """The application's newest transition (None when it has none or RLS hides it).

    Ordered by the uuidv7 id, generated at the insert and so after the move's row lock. `at` is
    the transaction start: a move that waited on the lock can carry an earlier one.
    """
    result = await session.execute(
        select(StageTransition.id)
        .where(StageTransition.application_id == application_id)
        .order_by(StageTransition.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()
