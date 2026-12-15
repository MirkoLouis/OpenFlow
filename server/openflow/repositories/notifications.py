"""Notification queries (tenant context must be set).

Every read and update names the user and takes `in_scope`, the filter on what they may see now.
"""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import ColumnElement, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.notification import Notification


async def insert_notifications(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_ids: Sequence[UUID],
    kind: str,
    title: str,
    body: str,
    link: str,
    created_by_job_id: UUID,
) -> None:
    """Insert the same message for every user."""
    # An empty list would otherwise insert one row of defaults.
    if not user_ids:
        return
    shared = {
        "org_id": org_id,
        "kind": kind,
        "title": title,
        "body": body,
        "link": link,
        "created_by_job_id": created_by_job_id,
    }
    await session.execute(
        insert(Notification), [{**shared, "user_id": user_id} for user_id in user_ids]
    )


async def list_for_user(
    session: AsyncSession, user_id: UUID, in_scope: ColumnElement[bool], limit: int
) -> Sequence[Notification]:
    """The user's newest visible notifications (uuidv7 ids sort by creation time)."""
    result = await session.execute(
        select(Notification)
        .where(Notification.user_id == user_id, in_scope)
        .order_by(Notification.id.desc())
        .limit(limit)
    )
    return result.scalars().all()


async def count_unread(session: AsyncSession, user_id: UUID, in_scope: ColumnElement[bool]) -> int:
    """How many of the user's visible notifications are unread."""
    result = await session.execute(
        select(func.count())
        .select_from(Notification)
        .where(Notification.user_id == user_id, in_scope, Notification.read_at.is_(None))
    )
    return result.scalar_one()


async def find_for_user(
    session: AsyncSession, user_id: UUID, in_scope: ColumnElement[bool], notification_id: UUID
) -> Notification | None:
    """The notification if it belongs to the user and is visible to them, else None."""
    result = await session.execute(
        select(Notification).where(
            Notification.id == notification_id, Notification.user_id == user_id, in_scope
        )
    )
    return result.scalar_one_or_none()


async def mark_read(
    session: AsyncSession, user_id: UUID, in_scope: ColumnElement[bool], notification_id: UUID
) -> bool:
    """Mark one visible notification of the user read; False when nothing changed."""
    result = await session.execute(
        update(Notification)
        .where(
            Notification.id == notification_id,
            Notification.user_id == user_id,
            in_scope,
            Notification.read_at.is_(None),
        )
        .values(read_at=func.now())
        .returning(Notification.id)
    )
    return result.first() is not None


async def mark_read_up_to(
    session: AsyncSession, user_id: UUID, in_scope: ColumnElement[bool], up_to: UUID
) -> int:
    """Mark the user's visible unread notifications up to this id read; returns how many changed."""
    result = await session.execute(
        update(Notification)
        .where(
            Notification.user_id == user_id,
            in_scope,
            Notification.id <= up_to,
            Notification.read_at.is_(None),
        )
        .values(read_at=func.now())
        .returning(Notification.id)
    )
    return len(result.all())
