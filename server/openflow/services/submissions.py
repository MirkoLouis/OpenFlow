"""Submission service: stage form validation, upsert per evaluator, permission-filtered reads."""

from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit, error_catalog
from openflow.core.authz import Principal
from openflow.core.errors import AppError
from openflow.engine.definition import PipelineDefinition
from openflow.engine.forms import validate_submission
from openflow.models.submission import FormSubmission
from openflow.repositories import applications as applications_repository
from openflow.repositories import submissions as submissions_repository
from openflow.schemas.submissions import EvaluatorOut, SubmissionCreate, SubmissionOut
from openflow.services import moves, pipelines, scope

SUBMIT_PERMISSION = "evaluation.submit"
EDIT_PERMISSION = "evaluation.edit_after_submit"
VIEW_OWN_PERMISSION = "evaluation.view_own"
VIEW_OTHERS_PERMISSION = "evaluation.view_others"


def to_out(row: submissions_repository.SubmissionViewRow) -> SubmissionOut:
    """Build the API item from a submission row, its form key and the evaluator's name."""
    submission, form_key, display_name = row
    return SubmissionOut(
        id=submission.id,
        stage_key=submission.stage_key,
        form_key=form_key,
        evaluator=EvaluatorOut(id=submission.evaluator_id, display_name=display_name),
        data=submission.data,
        submitted_at=submission.submitted_at,
        updated_at=submission.updated_at,
    )


def stage_form_key(definition: PipelineDefinition, stage_key: str) -> str:
    """The form key of the stage; raise submission.stage_has_no_form when it has none."""
    stage = moves.find_stage(definition, stage_key)
    if stage is not None and stage.form_key is not None:
        return stage.form_key
    raise AppError(error_catalog.SUBMISSION_STAGE_HAS_NO_FORM, details={"stage": stage_key})


async def submit(
    session: AsyncSession, principal: Principal, application_id: UUID, body: SubmissionCreate
) -> tuple[SubmissionOut, bool]:
    """Validate and upsert the principal's submission; returns (item, created).

    Visibility and scope are checked with a plain read first, so a caller outside their scope
    never takes a row lock. The application row is then locked, so two concurrent first
    submits by one evaluator serialize: the second finds the first's row and updates it.
    """
    await scope.assert_application_in_scope(session, principal, SUBMIT_PERMISSION, application_id)
    application = await applications_repository.get_application_for_update(session, application_id)
    # Only reachable if the row vanished between the scope check and the lock.
    if application is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND, "Application not found")
    if body.stage_key != application.current_stage_key:
        raise AppError(
            error_catalog.SUBMISSION_STAGE_NOT_CURRENT,
            details={
                "stage_key": body.stage_key,
                "current_stage_key": application.current_stage_key,
            },
        )
    loaded = await pipelines.get_version(session, application.pipeline_version_id)
    form_key = stage_form_key(loaded.definition, body.stage_key)
    if not moves.principal_holds_stage_role(principal, loaded.definition, body.stage_key):
        raise AppError(
            error_catalog.AUTHZ_STAGE_ROLE_NOT_ALLOWED,
            "Your role may not submit forms for this stage",
            {
                "stage": body.stage_key,
                "allowed_roles": moves.stage_allowed_roles(loaded.definition, body.stage_key),
            },
        )
    errors = validate_submission(loaded.forms[form_key], body.data)
    if errors:
        raise AppError(
            error_catalog.SUBMISSION_INVALID,
            details={
                "fields": [{"path": error.path, "message": error.message} for error in errors]
            },
        )
    existing_id = await submissions_repository.find_own_id(
        session, application_id, body.stage_key, principal.user_id
    )
    # Never trust the client for the form: it is the one pinned to the application's version.
    form_definition_id = loaded.form_ids[form_key]
    if existing_id is None:
        submission_id = await submissions_repository.insert_submission(
            session,
            org_id=principal.org_id,
            application_id=application_id,
            stage_key=body.stage_key,
            form_definition_id=form_definition_id,
            evaluator_id=principal.user_id,
            data=body.data,
        )
        action = "evaluation.submit"
    else:
        # Editing a stored submission is a separate permission.
        if not principal.has(EDIT_PERMISSION):
            raise moves.missing_permission(EDIT_PERMISSION)
        submission_id = existing_id
        await submissions_repository.update_submission_data(session, submission_id, body.data)
        action = "evaluation.update"
    # Only keys and ids go into the audit trail, never the answers.
    await audit.record(
        session,
        org_id=principal.org_id,
        actor_id=principal.user_id,
        action=action,
        entity_type="form_submission",
        entity_id=submission_id,
        data={
            "application_id": str(application_id),
            "stage_key": body.stage_key,
            "form_key": form_key,
        },
    )
    row = await submissions_repository.get_view(session, submission_id)
    return to_out(row), existing_id is None


async def list_submissions(
    session: AsyncSession, principal: Principal, application_id: UUID
) -> list[SubmissionOut]:
    """Own submissions always, plus others' within the view_others scope."""
    if await applications_repository.get_application(session, application_id) is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND, "Application not found")
    # Without view_others the scope clause is false(), leaving only the own rows.
    visible = or_(
        FormSubmission.evaluator_id == principal.user_id,
        scope.submission_scope_clause(principal, VIEW_OTHERS_PERMISSION),
    )
    rows = await submissions_repository.list_views(session, application_id, visible)
    return [to_out(row) for row in rows]
