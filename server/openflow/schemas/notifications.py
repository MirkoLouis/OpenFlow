"""Request and response models of the notification endpoints."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class NotificationOut(BaseModel):
    """One of the caller's notifications; link is an app route."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: str
    title: str
    body: str
    link: str
    read_at: datetime | None
    created_at: datetime


class NotificationListOut(BaseModel):
    """The newest notifications plus the unread count over all of them."""

    items: list[NotificationOut]
    unread_count: int


class ReadAllIn(BaseModel):
    """The newest notification the caller has seen; later ones stay unread."""

    up_to: UUID
