"""The application, candidate and stage values shared by the action handlers."""

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import error_catalog
from openflow.core.errors import AppError
from openflow.repositories import applications as applications_repository
from openflow.repositories import transitions as transitions_repository
from openflow.services import moves, pipelines

if TYPE_CHECKING:
    from openflow.worker.handlers import JobContext


@dataclass(frozen=True)
class TemplateContext:
    """The values behind a rendered message or document, plus the recipient address."""

    candidate_full_name: str
    candidate_email: str | None
    job_title: str
    job_department: str | None
    org_name: str
    stage_name: str
    application_id: UUID
    pipeline_version_id: UUID
    # The posting, for links into the app; not a template variable.
    job_id: UUID

    def as_template_variables(self) -> dict[str, dict[str, object]]:
        """The nested mappings the templates read; the email address is deliberately absent."""
        return {
            "candidate": {"full_name": self.candidate_full_name},
            "job": {"title": self.job_title, "department": self.job_department},
            "org": {"name": self.org_name},
            "stage": {"name": self.stage_name},
            "application": {"id": str(self.application_id)},
        }


def not_found(what: str) -> AppError:
    """A missing (or RLS-hidden) record the job refers to."""
    return AppError(error_catalog.RESOURCE_NOT_FOUND, f"{what} not found")


async def entered_stage_key(session: AsyncSession, transition_id: UUID | None) -> str:
    """The key of the stage the source transition entered."""
    # A job without a source transition cannot say which stage it is about.
    if transition_id is None:
        raise not_found("Source transition")
    to_stage = await transitions_repository.get_to_stage(session, transition_id)
    if to_stage is None:
        raise not_found("Source transition")
    return to_stage


async def stage_name_of(session: AsyncSession, version_id: UUID, transition_id: UUID | None) -> str:
    """The display name of the stage the source transition entered, from the pinned version."""
    to_stage = await entered_stage_key(session, transition_id)
    loaded = await pipelines.get_version(session, version_id)
    stage = moves.find_stage(loaded.definition, to_stage)
    # A system stage (not in the definition) has no configured name: fall back to its key.
    return stage.name if stage is not None else to_stage


async def load_template_context(session: AsyncSession, ctx: JobContext) -> TemplateContext:
    """Read the job's application, candidate, job, org and entered stage (under the job's org)."""
    if ctx.application_id is None:
        raise not_found("Application")
    subject = await applications_repository.get_email_subject(session, ctx.application_id)
    if subject is None:
        raise not_found("Application")
    stage_name = await stage_name_of(session, subject.pipeline_version_id, ctx.source_transition_id)
    return TemplateContext(
        candidate_full_name=subject.candidate_full_name,
        candidate_email=subject.candidate_email,
        job_title=subject.job_title,
        job_department=subject.job_department,
        org_name=subject.org_name,
        stage_name=stage_name,
        application_id=ctx.application_id,
        pipeline_version_id=subject.pipeline_version_id,
        job_id=subject.job_id,
    )
