"""Role, role grant and user-role link models."""

from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, org_id_column, uuid_primary_key


class Role(Base):
    """A named set of grants inside an org."""

    __tablename__ = "roles"
    __table_args__ = (UniqueConstraint("org_id", "key"), UniqueConstraint("org_id", "id"))

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column(index=False)
    key: Mapped[str]
    name: Mapped[str]
    preset_key: Mapped[str | None]
    is_locked: Mapped[bool] = mapped_column(server_default=text("false"))


class RoleGrant(Base):
    """A permission key granted to a role with a scope (keys live in the code registry)."""

    __tablename__ = "role_grants"
    __table_args__ = (
        CheckConstraint("scope IN ('all','assigned','own')", name="scope_valid"),
        # Same-org reference: a grant can only point at a role of its own org.
        ForeignKeyConstraint(["org_id", "role_id"], ["roles.org_id", "roles.id"]),
        Index("ix_role_grants_org_role", "org_id", "role_id"),
    )

    role_id: Mapped[UUID] = mapped_column(primary_key=True)
    permission_key: Mapped[str] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = org_id_column(index=False)
    scope: Mapped[str]


class UserRole(Base):
    """Assignment of a role to a user."""

    __tablename__ = "user_roles"

    __table_args__ = (
        # Same-org references: user and role must both belong to this row's org.
        ForeignKeyConstraint(["org_id", "user_id"], ["users.org_id", "users.id"]),
        ForeignKeyConstraint(["org_id", "role_id"], ["roles.org_id", "roles.id"]),
        Index("ix_user_roles_org_user", "org_id", "user_id"),
        Index("ix_user_roles_org_role", "org_id", "role_id"),
    )

    user_id: Mapped[UUID] = mapped_column(primary_key=True)
    role_id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = org_id_column(index=False)
