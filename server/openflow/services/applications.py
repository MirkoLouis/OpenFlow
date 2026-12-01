"""Applications: creation pinned to the job's pipeline version, with the initial transition."""

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit
from openflow.core.authz import Principal
from openflow.core.db import violated_constraint
from openflow.core.errors import AppError, Conflict, Forbidden, NotFound
from openflow.repositories import applications as applications_repository
from openflow.repositories import candidates as candidates_repository
from openflow.repositories import jobs as jobs_repository
from openflow.repositories import transitions as transitions_repository
from openflow.schemas.applications import ApplicationCreate, ApplicationOut
from openflow.services import scope

START_STAGE_KEY = "applied"
DUPLICATE_APPLICATION_CONSTRAINT = "applications_job_id_candidate_id_key"
VIEW_PERMISSION = "application.view"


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
    job = await jobs_repository.get_job(session, body.job_id)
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
