"""The remind_after_days job handler: nudge whoever can act on an application that stayed put."""

from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.actions.context import entered_stage_key, load_template_context, not_found
from openflow.core import error_catalog
from openflow.core.errors import AppError
from openflow.repositories import transitions as transitions_repository
from openflow.services import notifications, pipelines, recipients
from openflow.services.moves import MOVE_PERMISSION, principal_holds_stage_role

if TYPE_CHECKING:
    from openflow.worker.handlers import JobContext


async def run(session: AsyncSession, ctx: JobContext) -> AppError | None:
    """Remind the users who may move the application out of the stage, unless it left already."""
    if ctx.application_id is None:
        raise not_found("Application")
    stage_key = await entered_stage_key(session, ctx.source_transition_id)
    latest = await transitions_repository.get_latest_transition_id(session, ctx.application_id)
    # Any later transition makes the reminder stale, even one back into the same stage. The
    # application is deliberately not locked: a reminder must never block a move.
    if latest != ctx.source_transition_id:
        return AppError(error_catalog.REMINDER_STALE)
    context = await load_template_context(session, ctx)
    loaded = await pipelines.get_version(session, context.pipeline_version_id)
    principals = await recipients.active_principals(session, ctx.org_id)
    stage_holders = [
        principal
        for principal in principals
        if principal_holds_stage_role(principal, loaded.definition, stage_key)
    ]
    in_scope = await recipients.in_application_scope(
        session, stage_holders, MOVE_PERMISSION, context.application_id
    )
    days = ctx.payload["action"]["days"]
    unit = "day" if days == 1 else "days"
    return await notifications.notify(
        session,
        ctx,
        in_scope,
        kind="stage_reminder",
        title=f"{context.candidate_full_name} is still in {context.stage_name}",
        body=f"{context.job_title}: waiting for {days} {unit}",
        link=notifications.application_link(context.job_id, context.application_id),
    )
