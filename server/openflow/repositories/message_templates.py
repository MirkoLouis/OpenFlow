"""Message template and mock delivery queries (tenant context must be set)."""

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.message_template import EmailMockDelivery, MessageTemplate


async def insert_template(
    session: AsyncSession,
    *,
    org_id: UUID,
    pipeline_version_id: UUID,
    key: str,
    kind: str,
    content: dict[str, Any],
) -> UUID:
    """Insert an immutable template for a pipeline version and return its id."""
    result = await session.execute(
        postgres_insert(MessageTemplate)
        .values(
            org_id=org_id,
            pipeline_version_id=pipeline_version_id,
            key=key,
            kind=kind,
            content=content,
        )
        .returning(MessageTemplate.id)
    )
    return result.scalar_one()


async def get_template(
    session: AsyncSession, pipeline_version_id: UUID, kind: str, key: str
) -> MessageTemplate | None:
    """The template of a version by kind and key, or None."""
    result = await session.execute(
        select(MessageTemplate).where(
            MessageTemplate.pipeline_version_id == pipeline_version_id,
            MessageTemplate.kind == kind,
            MessageTemplate.key == key,
        )
    )
    return result.scalar_one_or_none()


async def record_mock_delivery(
    session: AsyncSession, *, org_id: UUID, idempotency_key: str, message_id: str
) -> bool:
    """Record a mock delivery; False when the idempotency key was already recorded."""
    result = await session.execute(
        postgres_insert(EmailMockDelivery)
        .values(org_id=org_id, idempotency_key=idempotency_key, message_id=message_id)
        .on_conflict_do_nothing(index_elements=["org_id", "idempotency_key"])
        .returning(EmailMockDelivery.id)
    )
    return result.scalar_one_or_none() is not None
