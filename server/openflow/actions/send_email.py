"""The send_email job handler: render the stage template for the candidate and deliver it."""

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit, error_catalog
from openflow.core.errors import AppError
from openflow.email.backends import EmailBackend
from openflow.email.message import OutgoingEmail
from openflow.email.templates import EmailContext, load_compiled, render_compiled
from openflow.repositories import applications as applications_repository
from openflow.repositories import transitions as transitions_repository
from openflow.services import moves, pipelines

if TYPE_CHECKING:
    from openflow.worker.handlers import JobContext


def not_found(what: str) -> AppError:
    """A missing (or RLS-hidden) record the job refers to."""
    return AppError(error_catalog.RESOURCE_NOT_FOUND, f"{what} not found")


async def stage_name_of(session: AsyncSession, version_id: UUID, transition_id: UUID | None) -> str:
    """The display name of the stage the source transition entered, from the pinned version."""
    # A job without a source transition cannot say which stage the email is about.
    if transition_id is None:
        raise not_found("Source transition")
    to_stage = await transitions_repository.get_to_stage(session, transition_id)
    if to_stage is None:
        raise not_found("Source transition")
    loaded = await pipelines.get_version(session, version_id)
    stage = moves.find_stage(loaded.definition, to_stage)
    # A system stage (not in the definition) has no configured name: fall back to its key.
    return stage.name if stage is not None else to_stage


async def run(session: AsyncSession, ctx: JobContext, *, backend: EmailBackend) -> None:
    """Render the job's template for the application's candidate, send it and audit the send."""
    # Everything is read under the job's org (the session carries the tenant context).
    if ctx.application_id is None:
        raise not_found("Application")
    subject = await applications_repository.get_email_subject(session, ctx.application_id)
    if subject is None:
        raise not_found("Application")
    # No address: a permanent failure, nothing to retry.
    if not subject.candidate_email:
        raise AppError(error_catalog.EMAIL_NO_RECIPIENT)
    stage_name = await stage_name_of(session, subject.pipeline_version_id, ctx.source_transition_id)
    template_key = ctx.payload["action"]["template"]
    compiled = await load_compiled(session, ctx.org_id, subject.pipeline_version_id, template_key)
    rendered = render_compiled(
        compiled,
        EmailContext(
            candidate_full_name=subject.candidate_full_name,
            job_title=subject.job_title,
            job_department=subject.job_department,
            org_name=subject.org_name,
            stage_name=stage_name,
            application_id=ctx.application_id,
        ),
    )
    message_id = await backend.send(
        OutgoingEmail(
            to=subject.candidate_email,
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
