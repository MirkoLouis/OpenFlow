"""Outbox models: queued background jobs and their append-only attempt log."""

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


class BackgroundJob(Base):
    """One unit of deferred work, written in the same transaction as the change causing it."""

    __tablename__ = "background_jobs"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('send_email', 'generate_document', 'notify_role', 'remind_after_days', "
            "'test_noop')",
            name="background_jobs_kind_valid",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'dead', 'cancelled')",
            name="background_jobs_status_valid",
        ),
        CheckConstraint("attempts >= 0", name="background_jobs_attempts_nonnegative"),
        CheckConstraint("max_attempts > 0", name="background_jobs_max_attempts_positive"),
        CheckConstraint(
            "(status = 'running') = (locked_by IS NOT NULL)",
            name="background_jobs_running_has_owner",
        ),
        UniqueConstraint("org_id", "idempotency_key"),
        UniqueConstraint("org_id", "id"),
        ForeignKeyConstraint(
            ["org_id", "application_id"], ["applications.org_id", "applications.id"]
        ),
        ForeignKeyConstraint(
            ["org_id", "source_transition_id"],
            ["stage_transitions.org_id", "stage_transitions.id"],
        ),
        Index("ix_background_jobs_status_run_at", "status", "run_at"),
        Index("ix_background_jobs_org_application", "org_id", "application_id"),
        Index("ix_background_jobs_org_source_transition", "org_id", "source_transition_id"),
        Index("ix_background_jobs_org_created_at", "org_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    kind: Mapped[str]
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    idempotency_key: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'queued'"))
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(server_default=text("6"))
    run_at: Mapped[datetime] = created_at_column()
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None]
    last_error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    application_id: Mapped[UUID | None]
    source_transition_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = created_at_column()
    # Means "last claim or retry": set by the claim (the worker reads it as the start time of the
    # running attempt) and by a manual retry; not a general modification time.
    updated_at: Mapped[datetime] = created_at_column()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BackgroundJobAttempt(Base):
    """One finished or abandoned try of a job; the app role may only INSERT and SELECT."""

    __tablename__ = "background_job_attempts"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ('succeeded', 'failed', 'lease_expired', 'released')",
            name="background_job_attempts_outcome_valid",
        ),
        ForeignKeyConstraint(
            ["org_id", "job_id"], ["background_jobs.org_id", "background_jobs.id"]
        ),
        Index("ix_background_job_attempts_org_job", "org_id", "job_id"),
        Index("ix_background_job_attempts_job_attempt", "job_id", "attempt"),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    job_id: Mapped[UUID]
    attempt: Mapped[int]
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = created_at_column()
    outcome: Mapped[str]
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    worker_id: Mapped[str | None]
