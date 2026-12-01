"""Central audit trail API: every service records security relevant events through here."""

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.repositories import audit


async def record(
    session: AsyncSession,
    *,
    org_id: UUID,
    actor_id: UUID | None,
    action: str,
    entity_type: str,
    entity_id: UUID | None,
    data: dict[str, Any] | None = None,
) -> None:
    """Append an audit row in the caller's transaction; never put secrets in data."""
    await audit.insert_audit_row(
        session,
        org_id=org_id,
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        data=data,
    )
