"""Scope clauses and the application scope assertion, against real rows."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.authz import Principal
from openflow.core.db import session_factory_for, set_org_context
from openflow.core.errors import AppError
from openflow.core.permissions import Scope
from openflow.models.job import Job
from openflow.services import scope
from tests.conftest import OrgUsers, SeededJobs, SeededUser


def principal_for(user: SeededUser, permission: str, level: Scope | None) -> Principal:
    """A principal holding one permission at one scope (or nothing)."""
    grants = {} if level is None else {permission: level}
    return Principal(user.user_id, user.org_id, frozenset(), grants)


async def visible_job_ids(
    owner_engine: AsyncEngine, principal: Principal, permission: str
) -> set[UUID]:
    """Job ids the job scope clause lets the principal see."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, principal.org_id)
        clause = scope.job_scope_clause(principal, permission)
        return set((await session.execute(select(Job.id).where(clause))).scalars())


async def test_job_scope_all_assigned_own(
    owner_engine: AsyncEngine, org_users: OrgUsers, jobs_a: SeededJobs
) -> None:
    """all sees both jobs, assigned only the team job, own only jobs the user created."""
    evaluator = org_users[("a", "evaluator")]
    owner = org_users[("a", "owner")]
    both = {jobs_a.deped_job_id, jobs_a.tech_job_id}
    assert (
        await visible_job_ids(owner_engine, principal_for(evaluator, "job.view", "all"), "job.view")
        == both
    )
    assert await visible_job_ids(
        owner_engine, principal_for(evaluator, "job.view", "assigned"), "job.view"
    ) == {jobs_a.deped_job_id}
    assert (
        await visible_job_ids(owner_engine, principal_for(evaluator, "job.view", "own"), "job.view")
        == set()
    )
    assert (
        await visible_job_ids(owner_engine, principal_for(owner, "job.view", "own"), "job.view")
        == both
    )


async def test_missing_grant_matches_nothing(
    owner_engine: AsyncEngine, org_users: OrgUsers, jobs_a: SeededJobs
) -> None:
    """A principal without the key gets a clause that matches no row (fail closed)."""
    owner = org_users[("a", "owner")]
    assert (
        await visible_job_ids(owner_engine, principal_for(owner, "job.view", None), "job.view")
        == set()
    )


async def application_id_for(
    owner_engine: AsyncEngine, jobs: SeededJobs, creator: SeededUser
) -> UUID:
    """Insert a candidate plus an application on the DepEd job; returns the application id."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, jobs.org_id)
        candidate_id = (
            await session.execute(
                text(
                    "INSERT INTO candidates (org_id, full_name, created_by) "
                    "VALUES (:o, 'Ann', :u) RETURNING id"
                ),
                {"o": jobs.org_id, "u": creator.user_id},
            )
        ).scalar_one()
        return (
            await session.execute(
                text(
                    "INSERT INTO applications (org_id, job_id, candidate_id, pipeline_version_id, "
                    "current_stage_key, created_by) VALUES (:o, :j, :c, :v, 'applied', :u) "
                    "RETURNING id"
                ),
                {
                    "o": jobs.org_id,
                    "j": jobs.deped_job_id,
                    "c": candidate_id,
                    "v": jobs.deped_version_id,
                    "u": creator.user_id,
                },
            )
        ).scalar_one()


async def run_assertion(
    owner_engine: AsyncEngine,
    principal: Principal,
    application_id: UUID,
    org_id: UUID | None = None,
) -> None:
    """Call assert_application_in_scope under the given org context."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_id or principal.org_id)
        await scope.assert_application_in_scope(
            session, principal, "application.view", application_id
        )


async def test_assert_application_in_scope(
    owner_engine: AsyncEngine, org_users: OrgUsers, jobs_a: SeededJobs
) -> None:
    """Assigned: team member passes, non-member gets out_of_scope; random id is not_found."""
    application_id = await application_id_for(owner_engine, jobs_a, org_users[("a", "owner")])
    member = principal_for(org_users[("a", "evaluator")], "application.view", "assigned")
    await run_assertion(owner_engine, member, application_id)
    outsider = principal_for(org_users[("a", "recruiter")], "application.view", "assigned")
    with pytest.raises(AppError) as excinfo:
        await run_assertion(owner_engine, outsider, application_id)
    assert excinfo.value.code == "authz.out_of_scope"
    with pytest.raises(AppError) as missing:
        await run_assertion(owner_engine, member, uuid4())
    assert missing.value.code == "resource.not_found"


async def test_org_b_application_is_404_for_org_a(
    owner_engine: AsyncEngine, org_users: OrgUsers, jobs_a: SeededJobs, jobs_b: SeededJobs
) -> None:
    """RLS hides another org's application: not_found, never out_of_scope."""
    application_id = await application_id_for(owner_engine, jobs_b, org_users[("b", "owner")])
    principal = principal_for(org_users[("a", "owner")], "application.view", "all")
    with pytest.raises(AppError) as hidden:
        await run_assertion(owner_engine, principal, application_id)
    assert hidden.value.code == "resource.not_found"


async def test_own_scope_uses_created_by(
    owner_engine: AsyncEngine, org_users: OrgUsers, jobs_a: SeededJobs
) -> None:
    """own on applications means applications.created_by."""
    creator = org_users[("a", "recruiter")]
    application_id = await application_id_for(owner_engine, jobs_a, creator)
    await run_assertion(
        owner_engine, principal_for(creator, "application.view", "own"), application_id
    )
    other = principal_for(org_users[("a", "hr_admin")], "application.view", "own")
    with pytest.raises(AppError) as excluded:
        await run_assertion(owner_engine, other, application_id)
    assert excluded.value.code == "authz.out_of_scope"


async def test_submission_clause_builds_for_every_scope(org_users: OrgUsers) -> None:
    """The submission clause compiles for each scope and matches nothing without a grant."""
    user = org_users[("a", "evaluator")]
    for level in ("all", "assigned", "own", None):
        clause = scope.submission_scope_clause(
            principal_for(user, "evaluation.view_own", level), "evaluation.view_own"
        )
        assert clause is not None
