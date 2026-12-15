"""The send_email job handler: render the stage template for the candidate and deliver it."""

from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.actions.context import load_template_context
from openflow.core import audit, error_catalog
from openflow.core.errors import AppError
from openflow.email.backends import EmailBackend
from openflow.email.message import OutgoingEmail
from openflow.email.templates import load_compiled, render_compiled

if TYPE_CHECKING:
    from openflow.worker.handlers import JobContext


async def run(session: AsyncSession, ctx: JobContext, *, backend: EmailBackend) -> None:
    """Render the job's template for the application's candidate, send it and audit the send."""
    # Everything is read under the job's org (the session carries the tenant context).
    context = await load_template_context(session, ctx)
    # No address: a permanent failure, nothing to retry.
    if not context.candidate_email:
        raise AppError(error_catalog.EMAIL_NO_RECIPIENT)
    template_key = ctx.payload["action"]["template"]
    compiled = await load_compiled(session, ctx.org_id, context.pipeline_version_id, template_key)
    rendered = render_compiled(compiled, context)
    message_id = await backend.send(
        OutgoingEmail(
            to=context.candidate_email,
            subject=rendered.subject,
            html=rendered.html,
            text=rendered.text,
            idempotency_key=ctx.idempotency_key,
        ),
        org_id=ctx.org_id,
    )
    # The audit row never carries the address.
    await audit.record(
        session,
        org_id=ctx.org_id,
        actor_id=None,
        action="email.sent",
        entity_type="application",
        entity_id=ctx.application_id,
        data={"job_id": str(ctx.job_id), "template": template_key, "message_id": message_id},
    )
