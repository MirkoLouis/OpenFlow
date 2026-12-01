"""User model."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import CITEXT
from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, created_at_column, org_id_column, uuid_primary_key


class User(Base):
    """A person belonging to one org; email is globally unique and case-insensitive."""

    __tablename__ = "users"

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column()
    email: Mapped[str] = mapped_column(CITEXT, unique=True)
    display_name: Mapped[str]
    password_hash: Mapped[str]
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = created_at_column()
