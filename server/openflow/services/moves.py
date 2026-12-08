"""Move service: one FOR UPDATE transaction enforcing version, transition, authorization, gate."""

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit, error_catalog
from openflow.core.authz import Principal
from openflow.core.errors import AppError
from openflow.engine.definition import GateCondition, PipelineDefinition, StageDefinition
from openflow.engine.gates import GateResult, evaluate_gate
from openflow.engine.validate import allowed_targets, forward_targets, gate_forms
from openflow.repositories import applications as applications_repository
from openflow.repositories import submissions as submissions_repository
from openflow.repositories import transitions as transitions_repository
from openflow.schemas.moves import MoveResult
from openflow.services import outbox, pipelines, scope

VIEW_PERMISSION = "application.view"
MOVE_PERMISSION = "application.move"
REJECT_PERMISSION = "application.reject"
WITHDRAW_PERMISSION = "application.withdraw_on_behalf"
OVERRIDE_PERMISSION = "application.override_gate"
REJECT_STAGE = "not_selected"
WITHDRAW_STAGE = "withdrawn"
SYSTEM_STAGE_PERMISSIONS = {REJECT_STAGE: REJECT_PERMISSION, WITHDRAW_STAGE: WITHDRAW_PERMISSION}


def permission_for_target(to_stage: str) -> str:
    """The permission a move to the target needs (reject and withdraw have their own)."""
    return SYSTEM_STAGE_PERMISSIONS.get(to_stage, MOVE_PERMISSION)


def missing_permission(permission: str) -> AppError:
    """The 403 naming the permission the principal lacks."""
    return AppError(error_catalog.AUTHZ_MISSING_PERMISSION, details={"permission": permission})


def find_stage(definition: PipelineDefinition, stage_key: str) -> StageDefinition | None:
    """The definition's stage with the key (None for system stages and unknown keys)."""
    for stage in definition.stages:
        if stage.key == stage_key:
            return stage
    return None


def stage_allowed_roles(definition: PipelineDefinition, stage_key: str) -> list[str]:
    """The current stage's allowed_roles; empty for `applied` and unknown stages."""
    stage = find_stage(definition, stage_key)
    return stage.allowed_roles if stage else []


def principal_holds_stage_role(
    principal: Principal, definition: PipelineDefinition, stage_key: str
) -> bool:
    """True when the stage lists no roles (any role) or the principal holds a listed one."""
    allowed_roles = stage_allowed_roles(definition, stage_key)
    # An empty list means any role holding the permission.
    if not allowed_roles:
        return True
    return bool(principal.role_keys.intersection(allowed_roles))


def stage_role_allows(
    principal: Principal, definition: PipelineDefinition, stage_key: str, to_stage: str
) -> bool:
    """True when the move is not stage-restricted or the principal holds a listed role."""
    # Withdrawing on behalf is never stage-restricted.
    if to_stage == WITHDRAW_STAGE:
        return True
    return principal_holds_stage_role(principal, definition, stage_key)


def current_gate(definition: PipelineDefinition, stage_key: str) -> GateCondition | None:
    """The exit gate of the stage (None for `applied`, terminals and gate-less stages)."""
    stage = find_stage(definition, stage_key)
    return stage.gate if stage else None


async def load_gate_submissions(
    session: AsyncSession,
    application_id: UUID,
    loaded: pipelines.LoadedVersion,
    gate: GateCondition,
) -> Mapping[str, Sequence[dict[str, Any]]]:
    """Map every form key the gate references to the application's submission data."""
    form_keys = set(gate_forms(gate))
    ids_by_key = {key: loaded.form_ids[key] for key in form_keys if key in loaded.form_ids}
    by_id = await submissions_repository.list_data_by_form(
        session, application_id, list(ids_by_key.values())
    )
    return {key: by_id.get(form_id, []) for key, form_id in ids_by_key.items()}


async def authorize_move(
    session: AsyncSession,
    principal: Principal,
    *,
    application_id: UUID,
    definition: PipelineDefinition,
    from_stage: str,
    to_stage: str,
) -> None:
    """Permission by target, then its scope on the application, then the stage role."""
    permission = permission_for_target(to_stage)
    if not principal.has(permission):
        raise missing_permission(permission)
    await scope.assert_application_in_scope(session, principal, permission, application_id)
    if stage_role_allows(principal, definition, from_stage, to_stage):
        return
    raise AppError(
        error_catalog.AUTHZ_STAGE_ROLE_NOT_ALLOWED,
        "Your role may not move applications out of this stage",
        {"stage": from_stage, "allowed_roles": stage_allowed_roles(definition, from_stage)},
    )


def authorize_gate_override(principal: Principal, reason: str | None) -> None:
    """Overriding a failed gate needs its permission and a non-blank reason."""
    if not principal.has(OVERRIDE_PERMISSION):
        raise missing_permission(OVERRIDE_PERMISSION)
    if not reason:
        raise AppError(error_catalog.MOVE_OVERRIDE_REASON_REQUIRED)


def gate_failed(result: GateResult) -> AppError:
    """The 422 carrying the gate's plain-English failure reasons."""
    return AppError(error_catalog.MOVE_GATE_FAILED, details={"reasons": list(result.failures)})


async def move_application(
    session: AsyncSession,
    principal: Principal,
    *,
    application_id: UUID,
    to_stage: str,
    expected_version: int,
    reason: str | None,
    override_gate: bool = False,
) -> MoveResult:
    """Move an application to another stage, enforcing every rule in one locked transaction."""
    clean_reason = (reason or "").strip() or None
    # The route only demands the view key: enforce its scope with a plain read first, so a
    # caller outside their scope never takes the row lock.
    await scope.assert_application_in_scope(session, principal, VIEW_PERMISSION, application_id)
    application = await applications_repository.get_application_for_update(session, application_id)
    # Only reachable if the row vanished between the scope check and the lock.
    if application is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND, "Application not found")
    if application.version != expected_version:
        raise AppError(
            error_catalog.MOVE_VERSION_CONFLICT, details={"current_version": application.version}
        )
    loaded = await pipelines.get_version(session, application.pipeline_version_id)
    from_stage = application.current_stage_key
    if to_stage not in allowed_targets(loaded.definition, from_stage):
        raise AppError(
            error_catalog.MOVE_TRANSITION_NOT_ALLOWED,
            details={"from_stage": from_stage, "to_stage": to_stage},
        )
    await authorize_move(
        session,
        principal,
        application_id=application_id,
        definition=loaded.definition,
        from_stage=from_stage,
        to_stage=to_stage,
    )
    gate_overridden = await _check_gate(
        session,
        principal,
        application_id,
        loaded,
        from_stage,
        to_stage,
        clean_reason,
        override_gate,
    )
    if to_stage == REJECT_STAGE and not clean_reason:
        raise AppError(error_catalog.MOVE_REASON_REQUIRED)
    return await _apply_move(
        session,
        principal,
        application_id,
        loaded,
        application.version,
        from_stage,
        to_stage,
        clean_reason,
        gate_overridden,
    )


async def _check_gate(
    session: AsyncSession,
    principal: Principal,
    application_id: UUID,
    loaded: pipelines.LoadedVersion,
    from_stage: str,
    to_stage: str,
    reason: str | None,
    override_gate: bool,
) -> bool:
    """Evaluate the exit gate of forward moves; return True when a failed gate was overridden."""
    gate = current_gate(loaded.definition, from_stage)
    if gate is None or to_stage not in forward_targets(loaded.definition, from_stage):
        return False
    submissions = await load_gate_submissions(session, application_id, loaded, gate)
    result = evaluate_gate(gate, submissions)
    if result.passed:
        return False
    if not override_gate:
        raise gate_failed(result)
    authorize_gate_override(principal, reason)
    return True


async def _apply_move(
    session: AsyncSession,
    principal: Principal,
    application_id: UUID,
    loaded: pipelines.LoadedVersion,
    version: int,
    from_stage: str,
    to_stage: str,
    reason: str | None,
    gate_overridden: bool,
) -> MoveResult:
    """Insert the transition, queue its on_enter jobs, bump the application and audit it."""
    transition_id = await transitions_repository.insert_transition(
        session,
        org_id=principal.org_id,
        application_id=application_id,
        from_stage=from_stage,
        to_stage=to_stage,
        actor_id=principal.user_id,
        reason=reason,
        gate_overridden=gate_overridden,
    )
    await applications_repository.advance_application(
        session, application_id, to_stage=to_stage, new_version=version + 1
    )
    # Queued in this transaction: the jobs exist if and only if the move commits.
    job_ids = await outbox.enqueue_stage_actions(
        session,
        org_id=principal.org_id,
        application_id=application_id,
        transition_id=transition_id,
        stage=find_stage(loaded.definition, to_stage),
    )
    await audit.record(
        session,
        org_id=principal.org_id,
        actor_id=principal.user_id,
        action="application.move",
        entity_type="application",
        entity_id=application_id,
        data={
            "from_stage": from_stage,
            "to_stage": to_stage,
            "gate_overridden": gate_overridden,
            "reason": reason,
            "job_ids": [str(job_id) for job_id in job_ids],
        },
    )
    return MoveResult(
        application_id=application_id,
        from_stage=from_stage,
        to_stage=to_stage,
        version=version + 1,
        gate_overridden=gate_overridden,
    )
