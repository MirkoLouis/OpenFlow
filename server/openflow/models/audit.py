"""Append-only audit log model."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKeyConstraint, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, org_id_column, uuid_primary_key


class AuditLogEntry(Base):
    """One recorded action; the app role may only INSERT and SELECT."""

    __tablename__ = "audit_log"
    __table_args__ = (
        # Same-org reference; a NULL actor_id skips the check (MATCH SIMPLE).
        ForeignKeyConstraint(["org_id", "actor_id"], ["users.org_id", "users.id"]),
        Index("ix_audit_log_org_actor", "org_id", "actor_id"),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    actor_id: Mapped[UUID | None]
    action: Mapped[str]
    entity_type: Mapped[str]
    entity_id: Mapped[UUID | None]
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
