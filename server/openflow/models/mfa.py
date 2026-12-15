"""Multi-factor sign-in models: login challenges, TOTP credentials and recovery codes."""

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


class LoginChallenge(Base):
    """A correct password waiting for its second step; at most one per user."""

    __tablename__ = "login_challenges"
    __table_args__ = (
        CheckConstraint("purpose IN ('code', 'setup')", name="login_challenges_purpose_valid"),
        CheckConstraint(
            "(purpose = 'setup') = (pending_secret IS NOT NULL)",
            name="login_challenges_secret_matches_purpose",
        ),
        UniqueConstraint("org_id", "user_id"),
        ForeignKeyConstraint(["org_id", "user_id"], ["users.org_id", "users.id"]),
        Index("ix_login_challenges_expires_at", "expires_at"),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    user_id: Mapped[UUID]
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    purpose: Mapped[str]
    # The encrypted secret of a setup in progress; set exactly when purpose is 'setup'.
    pending_secret: Mapped[bytes | None]
    created_at: Mapped[datetime] = created_at_column()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MfaCredential(Base):
    """A user's encrypted TOTP secret with its replay and lockout state."""

    __tablename__ = "mfa_credentials"
    __table_args__ = (
        UniqueConstraint("org_id", "user_id"),
        ForeignKeyConstraint(["org_id", "user_id"], ["users.org_id", "users.id"]),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    user_id: Mapped[UUID]
    secret: Mapped[bytes]
    # The last accepted time step: a step is usable only once.
    last_time_step: Mapped[int]
    failed_attempts: Mapped[int] = mapped_column(server_default=text("0"))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_column()


class MfaRecoveryCode(Base):
    """The hash of one single-use recovery code."""

    __tablename__ = "mfa_recovery_codes"
    __table_args__ = (
        UniqueConstraint("org_id", "user_id", "code_hash"),
        ForeignKeyConstraint(["org_id", "user_id"], ["users.org_id", "users.id"]),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    user_id: Mapped[UUID]
    code_hash: Mapped[bytes]
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_column()
