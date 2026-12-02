"""Applications: creation pinned to the job's pipeline version, with the initial transition."""

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit
from openflow.core.authz import Principal
from openflow.core.db import violated_constraint
from openflow.core.errors import AppError, Conflict, Forbidden, NotFound
from openflow.engine.definition import PipelineDefinition
from openflow.engine.gates import evaluate_gate
from openflow.engine.validate import allowed_targets, forward_targets
from openflow.models.application import Application
from openflow.repositories import applications as applications_repository
from openflow.repositories import candidates as candidates_repository
from openflow.repositories import jobs as jobs_repository
from openflow.repositories import transitions as transitions_repository
from openflow.schemas.applications import ApplicationCreate, ApplicationOut
from openflow.schemas.moves import AllowedMove
from openflow.services import scope
from openflow.services.moves import (
    REJECT_STAGE,
    current_gate,
    permission_for_target,
    stage_role_allows,
)
from openflow.services.pipelines import LoadedVersion

START_STAGE_KEY = "applied"
DUPLICATE_APPLICATION_CONSTRAINT = "applications_job_id_candidate_id_key"
VIEW_PERMISSION = "application.view"
# Labels of the system stages, which the definition does not name.
SYSTEM_STAGE_NAMES = {
    "applied": "Applied",
    "hired": "Hired",
    "not_selected": "Not selected",
    "withdrawn": "Withdrawn",
}


def stage_name(definition: PipelineDefinition, key: str) -> str:
    """Display name of a stage key: the definition's name, else the system label, else the key."""
    for stage in definition.stages:
        if stage.key == key:
            return stage.name
    return SYSTEM_STAGE_NAMES.get(key, key)


async def create_application(
    session: AsyncSession, principal: Principal, body: ApplicationCreate
) -> ApplicationOut:
    """Apply a candidate to an open job in the principal's application.view scope."""
    if not principal.has(VIEW_PERMISSION):
        raise Forbidden(
            "You do not have permission to do this",
            {"permission": VIEW_PERMISSION},
            code="missing_permission",
        )
    await scope.assert_job_in_scope(session, principal, VIEW_PERMISSION, body.job_id)
    # FOR SHARE: a concurrent close (which updates the row) waits, so it cannot slip past us.
    job = await jobs_repository.get_job(session, body.job_id, for_share=True)
    if job is None:
        raise NotFound("Job not found")
    if job.status != "open":
        raise AppError("job_not_open", "Applications need an open job", 422, {"status": job.status})
    # The composite FK would reject another org's candidate with a 500; answer 404 instead.
    if await candidates_repository.get_candidate(session, body.candidate_id) is None:
        raise NotFound("Candidate not found")
    try:
        # The savepoint keeps the outer transaction usable after a unique violation.
        async with session.begin_nested():
            application = await applications_repository.insert_application(
                session,
                org_id=principal.org_id,
                job_id=job.id,
                candidate_id=body.candidate_id,
                # Always the job's own version, never a client value.
                pipeline_version_id=job.pipeline_version_id,
                stage_key=START_STAGE_KEY,
                created_by=principal.user_id,
            )
    except IntegrityError as error:
        if violated_constraint(error) != DUPLICATE_APPLICATION_CONSTRAINT:
            raise
        raise Conflict(
            "This candidate already applied to this job", code="duplicate_application"
        ) from error
    await transitions_repository.insert_transition(
        session,
        org_id=principal.org_id,
        application_id=application.id,
        from_stage=None,
        to_stage=START_STAGE_KEY,
        actor_id=principal.user_id,
    )
    await audit.record(
        session,
        org_id=principal.org_id,
        actor_id=principal.user_id,
        action="application.create",
        entity_type="application",
        entity_id=application.id,
        data={"job_id": str(job.id), "candidate_id": str(body.candidate_id)},
    )
    return ApplicationOut.model_validate(application)


def allowed_moves_for(
    principal: Principal,
    loaded_version: LoadedVersion,
    application: Application,
    submissions: Mapping[str, Sequence[Mapping[str, Any]]],
) -> list[AllowedMove]:
    """The moves this principal could attempt from the application's stage (UI hint).

    Filters by permission and stage role. The scope of the permission is not evaluated here
    (it needs a query); move_application still enforces it, so a hint can be optimistic.
    """
    definition = loaded_version.definition
    stage_key = application.current_stage_key
    stage_order = [stage.key for stage in definition.stages]
    gate = current_gate(definition, stage_key)
    forward = forward_targets(definition, stage_key)
    # One gate evaluation shared by every forward target.
    gate_passed = evaluate_gate(gate, submissions).passed if gate is not None else None
    moves: list[AllowedMove] = []
    # Pipeline order first, then the system stages alphabetically.
    for target in sorted(
        allowed_targets(definition, stage_key),
        key=lambda key: (stage_order.index(key) if key in stage_order else len(stage_order), key),
    ):
        if not principal.has(permission_for_target(target)):
            continue
        if not stage_role_allows(principal, definition, stage_key, target):
            continue
        moves.append(
            AllowedMove(
                to_stage=target,
                name=stage_name(definition, target),
                requires_reason=target == REJECT_STAGE,
                gate_ok=gate_passed if target in forward else None,
            )
        )
    return moves
