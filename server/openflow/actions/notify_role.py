"""The notify_role job handler: tell in-scope holders of a role that an application arrived."""

from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.actions.context import load_template_context
from openflow.core.errors import AppError
from openflow.services import notifications, recipients
from openflow.services.moves import VIEW_PERMISSION

if TYPE_CHECKING:
    from openflow.worker.handlers import JobContext


async def run(session: AsyncSession, ctx: JobContext) -> AppError | None:
    """Notify every active holder of the action's role who may view the application."""
    context = await load_template_context(session, ctx)
    role_key = ctx.payload["action"]["role"]
    principals = await recipients.active_principals(session, ctx.org_id)
    holders = [principal for principal in principals if role_key in principal.role_keys]
    in_scope = await recipients.in_application_scope(
        session, holders, VIEW_PERMISSION, context.application_id
    )
    return await notifications.notify(
        session,
        ctx,
        in_scope,
        kind="stage_entered",
        title=f"{context.candidate_full_name} entered {context.stage_name}",
        body=context.job_title,
        link=notifications.application_link(context.job_id, context.application_id),
    )
