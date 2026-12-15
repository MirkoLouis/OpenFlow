"""Login session model (stores only the SHA-256 hash of the token)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKeyConstraint, Index, text
from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, created_at_column, org_id_column, uuid_primary_key


class UserSession(Base):
    """A browser session; named UserSession to avoid clashing with the ORM Session."""

    __tablename__ = "sessions"
    __table_args__ = (
        # Same-org reference: a session can only belong to a user of its own org.
        ForeignKeyConstraint(["org_id", "user_id"], ["users.org_id", "users.id"]),
        Index("ix_sessions_org_user", "org_id", "user_id"),
        CheckConstraint(
            "num_nulls(pending_mfa_secret, pending_mfa_replaces, pending_mfa_expires_at) IN (0, 3)",
            name="sessions_pending_mfa_complete",
        ),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    user_id: Mapped[UUID] = mapped_column(index=True)
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    created_at: Mapped[datetime] = created_at_column()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    # When the second factor was verified; NULL for a session made by the password alone.
    mfa_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A started MFA setup: the encrypted secret not yet confirmed, whether it replaces an
    # authenticator, and when it lapses. All three are set or all are NULL.
    pending_mfa_secret: Mapped[bytes | None] = mapped_column()
    pending_mfa_replaces: Mapped[bool | None] = mapped_column()
    pending_mfa_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Wrong codes typed for that setup; too many end it.
    pending_mfa_failures: Mapped[int] = mapped_column(server_default=text("0"))
