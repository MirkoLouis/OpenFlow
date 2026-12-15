"""Document model: an append-only record of one generated PDF stored on the file volume."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, created_at_column, org_id_column, uuid_primary_key


class Document(Base):
    """One generated PDF; the worker inserts it once and the app role can never change it."""

    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint("media_type IN ('application/pdf')", name="documents_media_type_check"),
        CheckConstraint("size > 0", name="documents_size_check"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="documents_sha256_check"),
        CheckConstraint(
            "storage_path NOT LIKE '%..%' AND storage_path NOT LIKE '/%'",
            name="documents_storage_path_check",
        ),
        UniqueConstraint("org_id", "id"),
        ForeignKeyConstraint(
            ["org_id", "application_id"], ["applications.org_id", "applications.id"]
        ),
        ForeignKeyConstraint(
            ["org_id", "created_by_job_id"], ["background_jobs.org_id", "background_jobs.id"]
        ),
        Index("ix_documents_org_application", "org_id", "application_id"),
        Index("ix_documents_org_created_by_job", "org_id", "created_by_job_id"),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    application_id: Mapped[UUID]
    template_key: Mapped[str]
    # Relative to FILE_STORAGE_DIR: <org_id>/<application_id>/<document_id>.pdf.
    storage_path: Mapped[str]
    media_type: Mapped[str]
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str]
    created_by_job_id: Mapped[UUID] = mapped_column(unique=True)
    created_at: Mapped[datetime] = created_at_column()
