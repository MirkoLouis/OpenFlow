"""Email models: immutable per-version message templates and the mock-provider delivery log."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, created_at_column, org_id_column, uuid_primary_key


class MessageTemplate(Base):
    """A template pinned to one pipeline version (UPDATE/DELETE are blocked in the DB)."""

    __tablename__ = "message_templates"
    __table_args__ = (
        CheckConstraint("kind IN ('email', 'document')", name="message_templates_kind_valid"),
        UniqueConstraint("pipeline_version_id", "kind", "key"),
        UniqueConstraint("org_id", "id"),
        ForeignKeyConstraint(
            ["org_id", "pipeline_version_id"],
            ["pipeline_versions.org_id", "pipeline_versions.id"],
        ),
        Index("ix_message_templates_org_version", "org_id", "pipeline_version_id"),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    pipeline_version_id: Mapped[UUID]
    key: Mapped[str]
    kind: Mapped[str]
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created_at_column()


class EmailMockDelivery(Base):
    """Dev/test record that the mock provider accepted a message (no address, no body)."""

    __tablename__ = "email_mock_deliveries"
    __table_args__ = (UniqueConstraint("org_id", "idempotency_key"),)

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    idempotency_key: Mapped[str]
    message_id: Mapped[str]
    delivered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
