"""Form submission queries (tenant context must be set)."""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.submission import FormSubmission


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
