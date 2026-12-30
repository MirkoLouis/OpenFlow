"""User model."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import CITEXT
from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, created_at_column, org_id_column, uuid_primary_key


class User(Base):
    """A person belonging to one org; the username is globally unique and case-insensitive."""

    __tablename__ = "users"
    # Target of composite same-org foreign keys; also serves org_id lookups.
    __table_args__ = (
        UniqueConstraint("org_id", "id"),
        CheckConstraint(
            "mfa_policy IN ('roles', 'required', 'not_required')", name="users_mfa_policy_valid"
        ),
    )

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    username: Mapped[str] = mapped_column(CITEXT, unique=True)
    # Contact information only; never used for signing in.
    email: Mapped[str | None] = mapped_column(CITEXT)
    display_name: Mapped[str]
    password_hash: Mapped[str]
    # Set only while the password is temporary.
    password_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    # Whether MFA is required: by the roles, always or never (core/mfa_policy.py).
    mfa_policy: Mapped[str] = mapped_column(server_default=text("'roles'"))
    # The first owner is asked at sign-in; until then the roles decide.
    mfa_choice_pending: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = created_at_column()
