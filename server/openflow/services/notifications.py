"""Notification service: the single place that writes in-app notifications."""

from collections.abc import Sequence
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit, error_catalog
from openflow.core.authz import Principal
from openflow.core.errors import AppError
from openflow.repositories import notifications as notifications_repository

if TYPE_CHECKING:
    from openflow.worker.handlers import JobContext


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
