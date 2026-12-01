"""Organisation (tenant) model."""

from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, created_at_column, uuid_primary_key


class Org(Base):
    """A tenant; its RLS policy is on id rather than org_id."""

    __tablename__ = "orgs"

    id: Mapped[UUID] = uuid_primary_key()
    name: Mapped[str]
    slug: Mapped[str] = mapped_column(unique=True)
    created_at: Mapped[datetime] = created_at_column()
