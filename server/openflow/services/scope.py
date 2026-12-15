"""Scope clauses: SQL filters that restrict a query to what a principal's grant covers.

The clause functions assume the route already demanded the permission (`require`); a principal
without the key gets `false()`, so a missing check can never widen access.
"""

from uuid import UUID

from sqlalchemy import ColumnElement, exists, false, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from openflow.core import error_catalog
from openflow.core.authz import Principal
from openflow.core.errors import AppError
from openflow.models.application import Application
from openflow.models.background_job import BackgroundJob
from openflow.models.candidate import Candidate
from openflow.models.job import Job, JobTeamMember
from openflow.models.notification import Notification
from openflow.models.submission import FormSubmission


def team_member_of_job(
    job_id_column: InstrumentedAttribute[UUID], user_id: UUID
) -> ColumnElement[bool]:
    """EXISTS a job_team row of the user for the job id the column holds."""
    return exists().where(JobTeamMember.job_id == job_id_column, JobTeamMember.user_id == user_id)


def job_scope_clause(principal: Principal, permission: str) -> ColumnElement[bool]:
    """Filter on `jobs`: all = org, assigned = user on the job team, own = created_by."""
    level = principal.scope(permission)
    if level == "all":
        return true()
    if level == "assigned":
        return team_member_of_job(Job.id, principal.user_id)
    if level == "own":
        return Job.created_by == principal.user_id
    return false()


def application_scope_clause(principal: Principal, permission: str) -> ColumnElement[bool]:
    """Filter on `applications`: assigned goes through the job's team, own = created_by."""
    level = principal.scope(permission)
    if level == "all":
        return true()
    if level == "assigned":
        return team_member_of_job(Application.job_id, principal.user_id)
    if level == "own":
        return Application.created_by == principal.user_id
    return false()


def candidate_scope_clause(principal: Principal, permission: str) -> ColumnElement[bool]:
    """Filter on `candidates`: assigned = an application on a job whose team has the user."""
    level = principal.scope(permission)
    if level == "all":
        return true()
    if level == "assigned":
        return exists().where(
            Application.candidate_id == Candidate.id,
            team_member_of_job(Application.job_id, principal.user_id),
        )
    if level == "own":
        return Candidate.created_by == principal.user_id
    return false()


def submission_scope_clause(principal: Principal, permission: str) -> ColumnElement[bool]:
    """Filter on `form_submissions`: assigned via the application's job team, own = evaluator."""
    level = principal.scope(permission)
    if level == "all":
        return true()
    if level == "assigned":
        return exists().where(
            Application.id == FormSubmission.application_id,
            team_member_of_job(Application.job_id, principal.user_id),
        )
    if level == "own":
        return FormSubmission.evaluator_id == principal.user_id
    return false()


def notification_scope_clause(principal: Principal, permission: str) -> ColumnElement[bool]:
    """Filter on `notifications`: the application of the job that wrote it must be in scope.

    Fails closed: a notification whose job has no application is hidden.
    """
    # Without a grant SQLAlchemy folds the conditions below to false and warns about lost joins.
    if principal.scope(permission) is None:
        return false()
    return exists().where(
        BackgroundJob.id == Notification.created_by_job_id,
        Application.id == BackgroundJob.application_id,
        application_scope_clause(principal, permission),
    )


def raise_unless_in_scope(in_scope: bool, what: str) -> None:
    """Raise authz.out_of_scope for a row that exists but is outside the clause."""
    if in_scope:
        return
    raise AppError(
        error_catalog.AUTHZ_OUT_OF_SCOPE,
        f"This {what.lower()} is outside your scope",
        {"resource": what.lower()},
    )


async def assert_in_scope(
    session: AsyncSession,
    id_column: InstrumentedAttribute[UUID],
    clause: ColumnElement[bool],
    resource_id: UUID,
    what: str,
) -> None:
    """not_found when RLS hides the row, authz.out_of_scope when the clause excludes it."""
    result = await session.execute(select(clause.label("in_scope")).where(id_column == resource_id))
    in_scope = result.scalar_one_or_none()
    # No row: missing or another org's (RLS).
    if in_scope is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND, f"{what} not found")
    raise_unless_in_scope(in_scope, what)


async def load_job_in_scope(
    session: AsyncSession, principal: Principal, permission: str, job_id: UUID
) -> Job:
    """The job row in one query, after the same not_found / out_of_scope checks as the assert."""
    clause = job_scope_clause(principal, permission)
    result = await session.execute(
        select(Job, clause.label("in_scope"))
        .where(Job.id == job_id)
        .execution_options(populate_existing=True)
    )
    row = result.one_or_none()
    # No row: missing or another org's (RLS).
    if row is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND, "Job not found")
    raise_unless_in_scope(row.in_scope, "Job")
    return row.Job


async def assert_job_in_scope(
    session: AsyncSession, principal: Principal, permission: str, job_id: UUID
) -> None:
    """Raise not_found / out_of_scope unless the job is visible under the permission's scope."""
    await assert_in_scope(session, Job.id, job_scope_clause(principal, permission), job_id, "Job")


async def assert_candidate_in_scope(
    session: AsyncSession, principal: Principal, permission: str, candidate_id: UUID
) -> None:
    """Raise not_found / out_of_scope unless the candidate is visible under the scope."""
    await assert_in_scope(
        session,
        Candidate.id,
        candidate_scope_clause(principal, permission),
        candidate_id,
        "Candidate",
    )


async def assert_application_in_scope(
    session: AsyncSession, principal: Principal, permission: str, application_id: UUID
) -> None:
    """Raise not_found / out_of_scope unless the application is visible under the scope."""
    await assert_in_scope(
        session,
        Application.id,
        application_scope_clause(principal, permission),
        application_id,
        "Application",
    )
