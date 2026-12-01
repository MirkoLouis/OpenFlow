"""Audit log queries (append-only)."""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def insert_audit_row(
    session: AsyncSession,
    *,
    org_id: UUID,
    actor_id: UUID | None,
    action: str,
    entity_type: str,
    entity_id: UUID | None,
    data: dict[str, Any] | None,
) -> None:
    """Append one audit row (the tenant context must already be set)."""
    await session.execute(
        text(
            "INSERT INTO audit_log (org_id, actor_id, action, entity_type, entity_id, data) "
            "VALUES (:org_id, :actor_id, :action, :entity_type, :entity_id, "
            "CAST(:data AS jsonb))"
        ),
        {
            "org_id": org_id,
            "actor_id": actor_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "data": None if data is None else json.dumps(data),
        },
    )
