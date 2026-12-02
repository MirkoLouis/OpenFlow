"""Jobs: scoped reads, creation from a published pipeline version, status and team changes."""

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit
from openflow.core.authz import Principal
from openflow.core.errors import AppError, Forbidden, NotFound, ValidationFailed
from openflow.models.job import Job
from openflow.repositories import jobs as jobs_repository
from openflow.repositories import pipelines as pipelines_repository
from openflow.schemas.jobs import JobCreate, JobDetailOut, JobOut, JobUpdate, TeamOut
from openflow.services import scope

# The only legal status moves (from, to); everything else is rejected.
ALLOWED_STATUS_TRANSITIONS = frozenset({("draft", "open"), ("open", "closed"), ("closed", "open")})
CLOSE_REOPEN_PERMISSION = "job.close_reopen"


async def list_jobs(session: AsyncSession, principal: Principal) -> list[JobOut]:
    """Jobs inside the principal's job.view scope."""
    rows = await jobs_repository.list_jobs(session, scope.job_scope_clause(principal, "job.view"))
    return [JobOut.model_validate(row) for row in rows]


async def get_job(session: AsyncSession, principal: Principal, job_id: UUID) -> JobDetailOut:
    """One job with its team; NotFound / out_of_scope per the job.view scope."""
    job = await scope.load_job_in_scope(session, principal, "job.view", job_id)
    team = await jobs_repository.list_team_user_ids(session, job_id)
    return JobDetailOut(**JobOut.model_validate(job).model_dump(), team_user_ids=team)


async def create_job(session: AsyncSession, principal: Principal, body: JobCreate) -> JobOut:
    """Create a draft job pinned to a pipeline version the org can see."""
    visible_org = await pipelines_repository.find_version_org(session, body.pipeline_version_id)
    # Missing or another org's version (RLS) is the same answer.
    if visible_org is None:
        raise AppError(
            "unknown_pipeline_version",
            "The pipeline version does not exist",
            422,
            {"pipeline_version_id": str(body.pipeline_version_id)},
        )
    job = await jobs_repository.insert_job(
        session,
        {
            **body.model_dump(),
            "org_id": principal.org_id,
            "status": "draft",
            "created_by": principal.user_id,
        },
    )
    await audit.record(
        session,
        org_id=principal.org_id,
        actor_id=principal.user_id,
        action="job.create",
        entity_type="job",
        entity_id=job.id,
        data={"pipeline_version_id": str(job.pipeline_version_id)},
    )
    return JobOut.model_validate(job)


def check_status_transition(current: str, target: str) -> None:
    """Raise 422 invalid_status_transition unless current -> target is allowed."""
    if (current, target) in ALLOWED_STATUS_TRANSITIONS:
        return
    raise AppError(
        "invalid_status_transition",
        f"A {current} job cannot become {target}",
        422,
        {"from": current, "to": target},
    )


async def authorize_status_change(
    session: AsyncSession, principal: Principal, job_id: UUID
) -> None:
    """A status change additionally needs job.close_reopen on this job."""
    if not principal.has(CLOSE_REOPEN_PERMISSION):
        raise Forbidden(
            "You do not have permission to do this",
            {"permission": CLOSE_REOPEN_PERMISSION},
            code="missing_permission",
        )
    await scope.assert_job_in_scope(session, principal, CLOSE_REOPEN_PERMISSION, job_id)


def check_merged_dates(job: Job, changes: dict[str, Any]) -> None:
    """Raise 422 when the dates after applying the changes would close before opening."""
    opens_at = changes.get("opens_at", job.opens_at)
    closes_at = changes.get("closes_at", job.closes_at)
    # Only compare when both end up set.
    if opens_at is None or closes_at is None or closes_at >= opens_at:
        return
    raise ValidationFailed("closes_at must not be before opens_at")


async def update_job(
    session: AsyncSession, principal: Principal, job_id: UUID, body: JobUpdate
) -> JobOut:
    """Edit a job's fields; a status field is checked against the transition table."""
    await scope.assert_job_in_scope(session, principal, "job.edit", job_id)
    changes = body.model_dump(exclude_unset=True)
    wants_status = "status" in changes
    if wants_status:
        await authorize_status_change(session, principal, job_id)
    job = await jobs_repository.get_job(session, job_id, for_update=True)
    if job is None:
        raise NotFound("Job not found")
    previous_status = job.status
    # A one-sided date change is checked against the stored other date.
    check_merged_dates(job, changes)
    # Re-sending the current status is a no-op, not a transition.
    if wants_status and changes["status"] == previous_status:
        del changes["status"]
    elif wants_status:
        check_status_transition(previous_status, changes["status"])
    if not changes:
        return JobOut.model_validate(job)
    job = await jobs_repository.update_job(session, job_id, changes)
    await audit.record(
        session,
        org_id=principal.org_id,
        actor_id=principal.user_id,
        action="job.update",
        entity_type="job",
        entity_id=job_id,
        data={"fields": sorted(changes), "status_from": previous_status, "status_to": job.status},
    )
    return JobOut.model_validate(job)


async def replace_team(
    session: AsyncSession, principal: Principal, job_id: UUID, user_ids: list[UUID]
) -> TeamOut:
    """Make the given org users the job's team; unknown ids are 422 unknown_users."""
    await scope.assert_job_in_scope(session, principal, "job.manage_team", job_id)
    # Lock the job row first so concurrent replacements run one after the other.
    if await jobs_repository.get_job(session, job_id, for_update=True) is None:
        raise NotFound("Job not found")
    wanted = sorted(set(user_ids))
    known = await jobs_repository.existing_user_ids(session, wanted)
    unknown = [user_id for user_id in wanted if user_id not in known]
    if unknown:
        raise AppError(
            "unknown_users",
            "Some users do not exist in this organization",
            422,
            {"user_ids": [str(user_id) for user_id in unknown]},
        )
    await jobs_repository.replace_team(
        session, org_id=principal.org_id, job_id=job_id, user_ids=wanted
    )
    await audit.record(
        session,
        org_id=principal.org_id,
        actor_id=principal.user_id,
        action="job.team_update",
        entity_type="job",
        entity_id=job_id,
        data={"user_ids": [str(user_id) for user_id in wanted]},
    )
    return TeamOut(user_ids=wanted)
