"""Application creation: pinning, applied transition, duplicates, job state, scope."""

import asyncio
from uuid import UUID, uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import (
    LoginAs,
    SeededJobs,
    assert_still_blocked,
    job_row_locked,
    set_grant_scope,
)


def error_code(response: httpx.Response) -> str:
    """The error envelope's code."""
    return response.json()["error"]["code"]


async def make_candidate(client: httpx.AsyncClient, email: str = "ann@x.test") -> str:
    """Create a candidate and return its id."""
    response = await client.post("/api/candidates", json={"full_name": "Ann", "email": email})
    return response.json()["id"]


async def test_create_application_writes_applied_transition(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """The application pins the job's version, starts at applied v1, with a NULL->applied row."""
    client = await login_as("recruiter")
    candidate_id = await make_candidate(client)
    response = await client.post(
        "/api/applications",
        json={
            "job_id": str(jobs_a.deped_job_id),
            "candidate_id": candidate_id,
            # A client-supplied version must be ignored (ruling 8).
            "pipeline_version_id": str(jobs_a.tech_version_id),
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["pipeline_version_id"] == str(jobs_a.deped_version_id)
    assert (body["current_stage_key"], body["version"]) == ("applied", 1)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(jobs_a.org_id)}
        )
        rows = (
            await connection.execute(
                text(
                    "SELECT from_stage, to_stage, actor_id FROM stage_transitions "
                    "WHERE application_id = :a"
                ),
                {"a": UUID(body["id"])},
            )
        ).all()
        audited = (
            await connection.execute(
                text("SELECT count(*) FROM audit_log WHERE action = 'application.create'")
            )
        ).scalar_one()
    assert [(row.from_stage, row.to_stage) for row in rows] == [(None, "applied")]
    assert rows[0].actor_id is not None
    assert audited == 1


async def test_application_on_draft_job_rejected(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """Only open jobs accept applications: 422 job_not_open."""
    client = await login_as("recruiter")
    draft = (
        await client.post(
            "/api/jobs",
            json={
                "title": "Draft",
                "headcount": 1,
                "pipeline_version_id": str(jobs_a.deped_version_id),
            },
        )
    ).json()
    candidate_id = await make_candidate(client)
    response = await client.post(
        "/api/applications", json={"job_id": draft["id"], "candidate_id": candidate_id}
    )
    assert (response.status_code, error_code(response)) == (422, "application.job_not_open")


async def test_duplicate_application_409(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """The same candidate on the same job twice is 409 duplicate_application."""
    client = await login_as("recruiter")
    body = {"job_id": str(jobs_a.deped_job_id), "candidate_id": await make_candidate(client)}
    assert (await client.post("/api/applications", json=body)).status_code == 201
    second = await client.post("/api/applications", json=body)
    assert (second.status_code, error_code(second)) == (409, "application.duplicate")


async def test_hiring_manager_cannot_create_application(
    login_as: LoginAs, jobs_a: SeededJobs
) -> None:
    """candidate.create is required."""
    recruiter = await login_as("recruiter")
    candidate_id = await make_candidate(recruiter)
    client = await login_as("hiring_manager")
    response = await client.post(
        "/api/applications",
        json={"job_id": str(jobs_a.deped_job_id), "candidate_id": candidate_id},
    )
    assert (response.status_code, error_code(response)) == (403, "authz.missing_permission")


async def test_other_org_job_or_candidate_is_404(
    login_as: LoginAs, jobs_a: SeededJobs, jobs_b: SeededJobs
) -> None:
    """A job or candidate of another org is not_found, never a constraint error."""
    client = await login_as("recruiter")
    own_candidate = await make_candidate(client)
    foreign_job = await client.post(
        "/api/applications",
        json={"job_id": str(jobs_b.deped_job_id), "candidate_id": own_candidate},
    )
    assert (foreign_job.status_code, error_code(foreign_job)) == (404, "resource.not_found")
    foreign_candidate = await client.post(
        "/api/applications",
        json={"job_id": str(jobs_a.deped_job_id), "candidate_id": str(uuid4())},
    )
    assert (foreign_candidate.status_code, error_code(foreign_candidate)) == (
        404,
        "resource.not_found",
    )


async def test_application_on_job_outside_view_scope_is_403(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """application.view limited to assigned jobs: applying to an unassigned job is 403."""
    await set_grant_scope(owner_engine, jobs_a.org_id, "recruiter", "application.view", "assigned")
    client = await login_as("recruiter")
    candidate_id = await make_candidate(client)
    response = await client.post(
        "/api/applications",
        json={"job_id": str(jobs_a.deped_job_id), "candidate_id": candidate_id},
    )
    assert (response.status_code, error_code(response)) == (403, "authz.out_of_scope")


async def test_create_application_waits_for_concurrent_job_update(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A concurrent close holds the job row; the application then sees the closed job."""
    client = await login_as("recruiter")
    candidate_id = await make_candidate(client)
    async with job_row_locked(owner_engine, jobs_a.org_id, jobs_a.deped_job_id) as closer:
        await closer.execute(
            text("UPDATE jobs SET status = 'closed' WHERE id = :j"), {"j": jobs_a.deped_job_id}
        )
        request = asyncio.create_task(
            client.post(
                "/api/applications",
                json={"job_id": str(jobs_a.deped_job_id), "candidate_id": candidate_id},
            )
        )
        await assert_still_blocked(request)
    response = await request
    assert (response.status_code, error_code(response)) == (422, "application.job_not_open")
