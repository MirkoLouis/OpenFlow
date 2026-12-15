"""Notification service: the worker writes notifications here; users list and read their own."""

from collections.abc import Sequence
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import ColumnElement
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit, error_catalog
from openflow.core.authz import Principal
from openflow.core.errors import AppError
from openflow.repositories import notifications as notifications_repository
from openflow.schemas.notifications import NotificationListOut, NotificationOut
from openflow.services import scope
from openflow.services.moves import VIEW_PERMISSION

if TYPE_CHECKING:
    from openflow.worker.handlers import JobContext

# How many of the newest notifications the bell lists.
LIST_LIMIT = 30


def application_link(job_id: UUID, application_id: UUID) -> str:
    """The app route that opens the application's panel on its job board."""
    return f"/jobs/{job_id}/applications/{application_id}"


async def notify(
    session: AsyncSession,
    ctx: JobContext,
    recipients: Sequence[Principal],
    *,
    kind: str,
    title: str,
    body: str,
    link: str,
) -> AppError | None:
    """Write one notification per recipient and audit it, in the job's transaction.

    Returns the no-recipients note (writing nothing) when there is nobody to notify.
    """
    if not recipients:
        return AppError(error_catalog.NOTIFICATION_NO_RECIPIENTS)
    user_ids = [recipient.user_id for recipient in recipients]
    await notifications_repository.insert_notifications(
        session,
        org_id=ctx.org_id,
        user_ids=user_ids,
        kind=kind,
        title=title,
        body=body,
        link=link,
        created_by_job_id=ctx.job_id,
    )
    await audit.record(
        session,
        org_id=ctx.org_id,
        actor_id=None,
        action="notification.created",
        entity_type="application",
        entity_id=ctx.application_id,
        data={
            "job_id": str(ctx.job_id),
            "kind": kind,
            "user_ids": [str(user_id) for user_id in user_ids],
        },
    )
    return None


def visible_to(principal: Principal) -> ColumnElement[bool]:
    """Need to know: titles name a candidate, so the caller must still see the application."""
    return scope.notification_scope_clause(principal, VIEW_PERMISSION)


async def list_own(session: AsyncSession, principal: Principal) -> NotificationListOut:
    """The caller's newest notifications and their total unread count."""
    in_scope = visible_to(principal)
    rows = await notifications_repository.list_for_user(
        session, principal.user_id, in_scope, LIST_LIMIT
    )
    unread_count = await notifications_repository.count_unread(session, principal.user_id, in_scope)
    return NotificationListOut(
        items=[NotificationOut.model_validate(row) for row in rows], unread_count=unread_count
    )


async def mark_read(session: AsyncSession, principal: Principal, notification_id: UUID) -> None:
    """Mark one own notification read; repeating it changes and audits nothing."""
    in_scope = visible_to(principal)
    changed = await notifications_repository.mark_read(
        session, principal.user_id, in_scope, notification_id
    )
    if changed:
        await audit.record(
            session,
            org_id=principal.org_id,
            actor_id=principal.user_id,
            action="notification.read",
            entity_type="notification",
            entity_id=notification_id,
        )
        return
    existing = await notifications_repository.find_for_user(
        session, principal.user_id, in_scope, notification_id
    )
    # Missing, another org's (RLS), another user's and out of scope are the same answer.
    if existing is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND, "Notification not found")


async def mark_all_read(session: AsyncSession, principal: Principal, up_to: UUID) -> None:
    """Mark the caller's notifications read up to `up_to`; newer, unseen ones stay unread."""
    count = await notifications_repository.mark_read_up_to(
        session, principal.user_id, visible_to(principal), up_to
    )
    # Nothing was unread: no write, so no audit row.
    if count == 0:
        return
    await audit.record(
        session,
        org_id=principal.org_id,
        actor_id=principal.user_id,
        action="notification.read_all",
        entity_type="notification",
        entity_id=None,
        data={"up_to": str(up_to), "count": count},
    )
