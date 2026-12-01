"""Pipeline template, immutable pipeline version and form definition models."""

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


class PipelineTemplate(Base):
    """A named, reusable process; phase 2 only uses kind 'pipeline'."""

    __tablename__ = "pipeline_templates"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('pipeline', 'stage', 'field_set')", name="pipeline_templates_kind_valid"
        ),
        UniqueConstraint("org_id", "id"),
        ForeignKeyConstraint(
            ["org_id", "source_template_version_id"],
            ["pipeline_versions.org_id", "pipeline_versions.id"],
            name="pipeline_templates_source_version_fkey",
            use_alter=True,
        ),
        Index("ix_pipeline_templates_org_source", "org_id", "source_template_version_id"),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    kind: Mapped[str]
    name: Mapped[str]
    is_builtin: Mapped[bool] = mapped_column(server_default=text("false"))
    source_template_version_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = created_at_column()


class PipelineVersion(Base):
    """An immutable published version of a template (UPDATE/DELETE are blocked in the DB)."""

    __tablename__ = "pipeline_versions"
    __table_args__ = (
        CheckConstraint("version >= 1", name="pipeline_versions_version_positive"),
        UniqueConstraint("template_id", "version"),
        UniqueConstraint("org_id", "id"),
        ForeignKeyConstraint(
            ["org_id", "template_id"], ["pipeline_templates.org_id", "pipeline_templates.id"]
        ),
        ForeignKeyConstraint(["org_id", "published_by"], ["users.org_id", "users.id"]),
        Index("ix_pipeline_versions_org_template", "org_id", "template_id"),
        Index("ix_pipeline_versions_org_published_by", "org_id", "published_by"),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    template_id: Mapped[UUID]
    version: Mapped[int]
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    published_by: Mapped[UUID | None]


class FormDefinition(Base):
    """An immutable form (JSON Schema plus UI schema) belonging to one pipeline version."""

    __tablename__ = "form_definitions"
    __table_args__ = (
        UniqueConstraint("pipeline_version_id", "key"),
        UniqueConstraint("org_id", "id"),
        ForeignKeyConstraint(
            ["org_id", "pipeline_version_id"],
            ["pipeline_versions.org_id", "pipeline_versions.id"],
        ),
        Index("ix_form_definitions_org_version", "org_id", "pipeline_version_id"),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    pipeline_version_id: Mapped[UUID]
    key: Mapped[str]
    title: Mapped[str]
    json_schema: Mapped[dict[str, Any]] = mapped_column(JSONB)
    ui_schema: Mapped[dict[str, Any]] = mapped_column(JSONB)
