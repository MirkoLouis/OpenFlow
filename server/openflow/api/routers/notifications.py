"""Notification endpoints: the caller's own list and read markers (any logged-in user)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from openflow.core.authz import Principal, authenticated
from openflow.core.db import DbSession
from openflow.schemas.notifications import NotificationListOut, ReadAllIn
from openflow.services import notifications as notifications_service

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("")
async def list_notifications(
    session: DbSession,
    principal: Annotated[Principal, Depends(authenticated())],
) -> NotificationListOut:
    """The caller's newest notifications and unread count."""
    return await notifications_service.list_own(session, principal)


@router.post("/read-all", status_code=204)
async def read_all_notifications(
    body: ReadAllIn,
    session: DbSession,
    principal: Annotated[Principal, Depends(authenticated())],
) -> None:
    """Mark the caller's notifications read, up to the newest one they have seen."""
    await notifications_service.mark_all_read(session, principal, body.up_to)


@router.post("/{notification_id}/read", status_code=204)
async def read_notification(
    notification_id: UUID,
    session: DbSession,
    principal: Annotated[Principal, Depends(authenticated())],
) -> None:
    """Mark one of the caller's notifications read."""
    await notifications_service.mark_read(session, principal, notification_id)
