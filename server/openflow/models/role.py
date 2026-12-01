"""Role, role grant and user-role link models."""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, org_id_column, uuid_primary_key


class Role(Base):
    """A named set of grants inside an org."""

    __tablename__ = "roles"
    __table_args__ = (UniqueConstraint("org_id", "key"),)

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column()
    key: Mapped[str]
    name: Mapped[str]
    preset_key: Mapped[str | None]
    is_locked: Mapped[bool] = mapped_column(server_default=text("false"))


class RoleGrant(Base):
    """A permission key granted to a role with a scope (keys live in the code registry)."""

    __tablename__ = "role_grants"
    __table_args__ = (CheckConstraint("scope IN ('all','assigned','own')", name="scope_valid"),)

    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), primary_key=True)
    permission_key: Mapped[str] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = org_id_column()
    scope: Mapped[str]


class UserRole(Base):
    """Assignment of a role to a user."""

    __tablename__ = "user_roles"

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    # Indexed explicitly: the composite PK only serves lookups that lead with user_id.
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), primary_key=True, index=True)
    org_id: Mapped[UUID] = org_id_column()
