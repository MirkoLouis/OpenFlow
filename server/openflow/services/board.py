"""Read models for the job board and the application detail page."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import error_catalog
from openflow.core.authz import Principal
from openflow.core.errors import AppError
from openflow.engine.definition import PipelineDefinition
from openflow.repositories import applications as applications_repository
from openflow.repositories import candidates as candidates_repository
from openflow.repositories import jobs as jobs_repository
from openflow.repositories import transitions as transitions_repository
from openflow.schemas.board import (
    ActorOut,
    ApplicationDetailOut,
    BoardCard,
    BoardColumn,
    BoardOut,
    CurrentFormOut,
    HistoryEntry,
)
from openflow.schemas.jobs import JobOut
from openflow.services import scope
from openflow.services.applications import (
    START_STAGE_KEY,
    SYSTEM_STAGE_NAMES,
    allowed_moves_for,
    stage_name,
)
from openflow.services.candidates import to_candidate_out
from openflow.services.moves import current_gate, find_stage, load_gate_submissions
from openflow.services.pipelines import LoadedVersion, get_version

logger = structlog.get_logger(__name__)

VIEW_PERMISSION = "application.view"
SECONDS_PER_DAY = 86400
# System stages after the pipeline's own; each one is its own milestone.
TERMINAL_STAGE_KEYS = ("hired", "not_selected", "withdrawn")


def column_skeleton(definition: PipelineDefinition) -> list[BoardColumn]:
    """Empty columns: applied, the definition's stages in order, then the terminals."""
    columns = [
        BoardColumn(
            stage_key=START_STAGE_KEY,
            name=SYSTEM_STAGE_NAMES[START_STAGE_KEY],
            milestone=START_STAGE_KEY,
            applications=[],
        )
    ]
    # The pipeline's own stages keep their definition order and names.
    for stage in definition.stages:
        columns.append(
            BoardColumn(
                stage_key=stage.key, name=stage.name, milestone=stage.milestone, applications=[]
            )
        )
    # Terminal stages are named by the system, and are their own milestones.
    for key in TERMINAL_STAGE_KEYS:
        columns.append(
            BoardColumn(stage_key=key, name=SYSTEM_STAGE_NAMES[key], milestone=key, applications=[])
        )
    return columns


def whole_days_since(moment: datetime, now: datetime) -> int:
    """Floor of the whole days elapsed (never negative)."""
    return max(0, int((now - moment).total_seconds() // SECONDS_PER_DAY))


async def get_board(session: AsyncSession, principal: Principal, job_id: UUID) -> BoardOut:
    """The job's columns holding the applications inside the principal's view scope."""
    await scope.assert_job_in_scope(session, principal, VIEW_PERMISSION, job_id)
    job = await jobs_repository.get_job(session, job_id)
    if job is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND, "Job not found")
    loaded = await get_version(session, job.pipeline_version_id)
    columns = column_skeleton(loaded.definition)
    by_key = {column.stage_key: column for column in columns}
    rows = await applications_repository.list_board_rows(
        session, job_id, scope.application_scope_clause(principal, VIEW_PERMISSION)
    )
    now = datetime.now(UTC)
    # One card per application, filed under its current stage.
    for application_id, name, stage_key, version, entered_at in rows:
        column = by_key.get(stage_key)
        # A stage the pinned definition does not know is a data problem: log it loudly and
        # leave the card out, so one bad row cannot break the whole board.
        if column is None:
            logger.error(
                "board_card_unknown_stage",
                application_id=str(application_id),
                stage_key=stage_key,
                job_id=str(job_id),
            )
            continue
        column.applications.append(
            BoardCard(
                id=application_id,
                candidate_name=name,
                days_in_stage=whole_days_since(entered_at, now),
                version=version,
            )
        )
    return BoardOut(job=JobOut.model_validate(job), columns=columns)


def current_form_for(loaded: LoadedVersion, stage_key: str) -> CurrentFormOut | None:
    """The stage's form from the pinned version; None for stages without one."""
    stage = find_stage(loaded.definition, stage_key)
    if stage is None or stage.form_key is None:
        return None
    form = loaded.forms[stage.form_key]
    return CurrentFormOut(
        key=form.key,
        json_schema=form.json_schema,
        ui_schema={
            field_key: field.model_dump(mode="json", exclude_none=True)
            for field_key, field in form.ui_schema.items()
        },
    )


async def get_application_detail(
    session: AsyncSession, principal: Principal, application_id: UUID
) -> ApplicationDetailOut:
    """One application: job, masked candidate, history, allowed moves and the stage form."""
    await scope.assert_application_in_scope(session, principal, VIEW_PERMISSION, application_id)
    application = await applications_repository.get_application(session, application_id)
    if application is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND, "Application not found")
    job = await jobs_repository.get_job(session, application.job_id)
    candidate = await candidates_repository.get_candidate(session, application.candidate_id)
    if job is None or candidate is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND, "Application not found")
    loaded = await get_version(session, application.pipeline_version_id)
    gate = current_gate(loaded.definition, application.current_stage_key)
    # Gate submissions are only needed when the current stage has a gate.
    submissions: Mapping[str, Sequence[dict[str, Any]]] = {}
    if gate is not None:
        submissions = await load_gate_submissions(session, application.id, loaded, gate)
    history = await transitions_repository.list_history(session, application.id)
    return ApplicationDetailOut(
        id=application.id,
        version=application.version,
        current_stage_key=application.current_stage_key,
        current_stage_name=stage_name(loaded.definition, application.current_stage_key),
        job=JobOut.model_validate(job),
        candidate=to_candidate_out(principal, candidate),
        history=[
            HistoryEntry(
                id=transition.id,
                from_stage=transition.from_stage,
                from_stage_name=(
                    None
                    if transition.from_stage is None
                    else stage_name(loaded.definition, transition.from_stage)
                ),
                to_stage=transition.to_stage,
                to_stage_name=stage_name(loaded.definition, transition.to_stage),
                actor=(
                    None
                    if transition.actor_id is None or actor_name is None
                    else ActorOut(id=transition.actor_id, display_name=actor_name)
                ),
                reason=transition.reason,
                gate_overridden=transition.gate_overridden,
                at=transition.at,
            )
            for transition, actor_name in history
        ],
        allowed_moves=allowed_moves_for(principal, loaded, application, submissions),
        current_form=current_form_for(loaded, application.current_stage_key),
    )
