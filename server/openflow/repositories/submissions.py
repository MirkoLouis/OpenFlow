"""Form submission queries (tenant context must be set)."""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Select, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.pipeline import FormDefinition
from openflow.models.submission import FormSubmission
from openflow.models.user import User

# A submission with its form key and the evaluator's display name.
SubmissionViewRow = tuple[FormSubmission, str, str]


async def list_data_by_form(
    session: AsyncSession, application_id: UUID, form_definition_ids: Sequence[UUID]
) -> dict[UUID, list[dict[str, Any]]]:
    """Submission data of one application grouped by form definition id."""
    grouped: dict[UUID, list[dict[str, Any]]] = {}
    # No forms referenced: nothing to load.
    if not form_definition_ids:
        return grouped
    result = await session.execute(
        select(FormSubmission.form_definition_id, FormSubmission.data).where(
            FormSubmission.application_id == application_id,
            FormSubmission.form_definition_id.in_(form_definition_ids),
        )
    )
    # Group the rows by the form they answer.
    for form_definition_id, data in result.all():
        grouped.setdefault(form_definition_id, []).append(data)
    return grouped


def _view_query() -> Select[*SubmissionViewRow]:
    """Submissions joined with their form key and evaluator display name."""
    return (
        select(FormSubmission, FormDefinition.key, User.display_name)
        .join(FormDefinition, FormDefinition.id == FormSubmission.form_definition_id)
        .join(User, User.id == FormSubmission.evaluator_id)
    )


async def list_views(
    session: AsyncSession, application_id: UUID, visible: ColumnElement[bool]
) -> list[SubmissionViewRow]:
    """The application's submissions matching the clause, oldest first (with form key, name)."""
    result = await session.execute(
        _view_query()
        .where(FormSubmission.application_id == application_id, visible)
        .order_by(FormSubmission.submitted_at, FormSubmission.id)
    )
    return [(row[0], row[1], row[2]) for row in result.all()]


async def get_view(session: AsyncSession, submission_id: UUID) -> SubmissionViewRow:
    """One submission with its form key and evaluator display name (must exist)."""
    result = await session.execute(_view_query().where(FormSubmission.id == submission_id))
    row = result.one()
    return row[0], row[1], row[2]


async def find_own_id(
    session: AsyncSession, application_id: UUID, stage_key: str, evaluator_id: UUID
) -> UUID | None:
    """The id of the evaluator's submission for the stage, if one exists."""
    result = await session.execute(
        select(FormSubmission.id).where(
            FormSubmission.application_id == application_id,
            FormSubmission.stage_key == stage_key,
            FormSubmission.evaluator_id == evaluator_id,
        )
    )
    return result.scalar_one_or_none()


async def insert_submission(
    session: AsyncSession,
    *,
    org_id: UUID,
    application_id: UUID,
    stage_key: str,
    form_definition_id: UUID,
    evaluator_id: UUID,
    data: dict[str, Any],
) -> UUID:
    """Insert a submission and return its id."""
    result = await session.execute(
        insert(FormSubmission)
        .values(
            org_id=org_id,
            application_id=application_id,
            stage_key=stage_key,
            form_definition_id=form_definition_id,
            evaluator_id=evaluator_id,
            data=data,
        )
        .returning(FormSubmission.id)
    )
    return result.scalar_one()


async def update_submission_data(
    session: AsyncSession, submission_id: UUID, data: dict[str, Any]
) -> None:
    """Replace the answers and refresh updated_at (updated_at is service-maintained)."""
    await session.execute(
        update(FormSubmission)
        .where(FormSubmission.id == submission_id)
        .values(data=data, updated_at=func.now())
    )
