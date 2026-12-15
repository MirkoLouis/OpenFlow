"""Notification model: one in-app message for one user, written by a background job."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, created_at_column, org_id_column, uuid_primary_key


class Notification(Base):
    """One message for one user; only read_at changes after the insert."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('stage_entered', 'stage_reminder')", name="notifications_kind_valid"
        ),
        CheckConstraint(
            "link LIKE '/%' AND link NOT LIKE '//%'", name="notifications_link_is_app_route"
        ),
        UniqueConstraint("created_by_job_id", "user_id"),
        UniqueConstraint("org_id", "id"),
        ForeignKeyConstraint(["org_id", "user_id"], ["users.org_id", "users.id"]),
        ForeignKeyConstraint(
            ["org_id", "created_by_job_id"], ["background_jobs.org_id", "background_jobs.id"]
        ),
        Index("ix_notifications_org_user", "org_id", "user_id", text("id DESC")),
        Index("ix_notifications_org_created_by_job", "org_id", "created_by_job_id"),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    user_id: Mapped[UUID]
    kind: Mapped[str]
    title: Mapped[str]
    body: Mapped[str]
    # An app route such as /jobs/<id>/applications/<id>, never an absolute URL.
    link: Mapped[str]
    created_by_job_id: Mapped[UUID]
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_column()
