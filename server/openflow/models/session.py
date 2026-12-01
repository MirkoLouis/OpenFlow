"""Login session model (stores only the SHA-256 hash of the token)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, text
from sqlalchemy.orm import Mapped, mapped_column

from openflow.models.base import Base, created_at_column, org_id_column, uuid_primary_key


class UserSession(Base):
    """A browser session; named UserSession to avoid clashing with the ORM Session."""

    __tablename__ = "sessions"

    id: Mapped[UUID] = uuid_primary_key()
    org_id: Mapped[UUID] = org_id_column()
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    created_at: Mapped[datetime] = created_at_column()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
