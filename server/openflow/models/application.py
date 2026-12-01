"""Application and stage transition models."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, created_at_column, org_id_column, uuid_primary_key


class Application(Base):
    """A candidate's application to a job, pinned to the job's pipeline version."""

    __tablename__ = "applications"
    __table_args__ = (
        CheckConstraint("version >= 1", name="applications_version_positive"),
        UniqueConstraint("job_id", "candidate_id"),
        UniqueConstraint("org_id", "id"),
        ForeignKeyConstraint(["org_id", "job_id"], ["jobs.org_id", "jobs.id"]),
        ForeignKeyConstraint(["org_id", "candidate_id"], ["candidates.org_id", "candidates.id"]),
        ForeignKeyConstraint(
            ["org_id", "pipeline_version_id"],
            ["pipeline_versions.org_id", "pipeline_versions.id"],
        ),
        ForeignKeyConstraint(["org_id", "created_by"], ["users.org_id", "users.id"]),
        Index("ix_applications_org_job", "org_id", "job_id"),
        Index("ix_applications_org_candidate", "org_id", "candidate_id"),
        Index("ix_applications_org_version", "org_id", "pipeline_version_id"),
        Index("ix_applications_org_created_by", "org_id", "created_by"),
        Index("ix_applications_job_stage", "job_id", "current_stage_key"),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    job_id: Mapped[UUID]
    candidate_id: Mapped[UUID]
    pipeline_version_id: Mapped[UUID]
    current_stage_key: Mapped[str]
    # Optimistic concurrency counter, bumped by every move.
    version: Mapped[int] = mapped_column(server_default=text("1"))
    created_by: Mapped[UUID | None]
    created_at: Mapped[datetime] = created_at_column()
    # Maintained by the service on every change (no trigger).
    updated_at: Mapped[datetime] = created_at_column()


class StageTransition(Base):
    """One move of an application between stages; the app role may only INSERT and SELECT."""

    __tablename__ = "stage_transitions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "application_id"], ["applications.org_id", "applications.id"]
        ),
        ForeignKeyConstraint(["org_id", "actor_id"], ["users.org_id", "users.id"]),
        Index("ix_stage_transitions_org_application", "org_id", "application_id"),
        Index("ix_stage_transitions_org_actor", "org_id", "actor_id"),
        Index("ix_stage_transitions_application_at", "application_id", "at"),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    application_id: Mapped[UUID]
    from_stage: Mapped[str | None]
    to_stage: Mapped[str]
    actor_id: Mapped[UUID | None]
    reason: Mapped[str | None]
    gate_overridden: Mapped[bool] = mapped_column(server_default=text("false"))
    at: Mapped[datetime] = created_at_column()
