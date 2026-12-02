"""Form submission model."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, created_at_column, org_id_column, uuid_primary_key


class FormSubmission(Base):
    """One evaluator's answers to a stage form for an application."""

    __tablename__ = "form_submissions"
    __table_args__ = (
        UniqueConstraint("application_id", "stage_key", "evaluator_id"),
        ForeignKeyConstraint(
            ["org_id", "application_id"], ["applications.org_id", "applications.id"]
        ),
        ForeignKeyConstraint(
            ["org_id", "form_definition_id"], ["form_definitions.org_id", "form_definitions.id"]
        ),
        ForeignKeyConstraint(["org_id", "evaluator_id"], ["users.org_id", "users.id"]),
        Index("ix_form_submissions_org_application", "org_id", "application_id"),
        Index("ix_form_submissions_org_form", "org_id", "form_definition_id"),
        Index("ix_form_submissions_org_evaluator", "org_id", "evaluator_id"),
        Index("ix_form_submissions_data", "data", postgresql_using="gin"),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    application_id: Mapped[UUID]
    stage_key: Mapped[str]
    form_definition_id: Mapped[UUID]
    evaluator_id: Mapped[UUID]
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    submitted_at: Mapped[datetime] = created_at_column()
    # Maintained by the service on every edit (no trigger).
    updated_at: Mapped[datetime] = created_at_column()
