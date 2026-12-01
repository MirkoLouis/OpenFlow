"""Job and job team models."""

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


class Job(Base):
    """An opening that runs on one published pipeline version."""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("headcount > 0", name="jobs_headcount_positive"),
        CheckConstraint("status IN ('draft', 'open', 'closed')", name="jobs_status_valid"),
        UniqueConstraint("org_id", "id"),
        ForeignKeyConstraint(
            ["org_id", "pipeline_version_id"],
            ["pipeline_versions.org_id", "pipeline_versions.id"],
        ),
        ForeignKeyConstraint(["org_id", "created_by"], ["users.org_id", "users.id"]),
        Index("ix_jobs_org_version", "org_id", "pipeline_version_id"),
        Index("ix_jobs_org_created_by", "org_id", "created_by"),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    title: Mapped[str]
    department: Mapped[str | None]
    location: Mapped[str | None]
    headcount: Mapped[int] = mapped_column(server_default=text("1"))
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    pipeline_version_id: Mapped[UUID]
    opens_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closes_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    custom: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_by: Mapped[UUID | None]
    created_at: Mapped[datetime] = created_at_column()


class JobTeamMember(Base):
    """A user assigned to a job; drives the `assigned` scope."""

    __tablename__ = "job_team"
    __table_args__ = (
        ForeignKeyConstraint(["org_id", "job_id"], ["jobs.org_id", "jobs.id"]),
        ForeignKeyConstraint(["org_id", "user_id"], ["users.org_id", "users.id"]),
        Index("ix_job_team_org_job", "org_id", "job_id"),
        Index("ix_job_team_org_user", "org_id", "user_id"),
    )

    job_id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = org_id_column(index=False)
