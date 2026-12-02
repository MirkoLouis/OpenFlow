"""Candidate model."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ForeignKeyConstraint, Index, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import CITEXT, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, created_at_column, org_id_column, uuid_primary_key


class Candidate(Base):
    """A person applying to jobs; email is unique per org when present."""

    __tablename__ = "candidates"
    __table_args__ = (
        UniqueConstraint("org_id", "id"),
        ForeignKeyConstraint(["org_id", "created_by"], ["users.org_id", "users.id"]),
        Index("ix_candidates_org_created_by", "org_id", "created_by"),
        Index(
            "ux_candidates_org_email",
            "org_id",
            text("lower(email::text)"),
            unique=True,
            postgresql_where=text("email IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    full_name: Mapped[str]
    email: Mapped[str | None] = mapped_column(CITEXT)
    phone: Mapped[str | None]
    custom: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_by: Mapped[UUID | None]
    created_at: Mapped[datetime] = created_at_column()
