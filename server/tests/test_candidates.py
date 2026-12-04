"""Candidate routes: creation, duplicate detection, sensitive-field masking, scoping."""

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import LoginAs, OrgUsers, SeededJobs, set_grant_scope


def error_code(response: httpx.Response) -> str:
    """The error envelope's code."""
    return response.json()["error"]["code"]


async def create_candidate(client: httpx.AsyncClient, email: str = "ann@x.test") -> httpx.Response:
    """POST a candidate."""
    return await client.post(
        "/api/candidates", json={"full_name": "Ann Cruz", "email": email, "phone": "0917"}
    )


async def test_create_candidate_returns_sensitive_for_recruiter(login_as: LoginAs) -> None:
    """A recruiter holds view_sensitive, so contact fields are present."""
    client = await login_as("recruiter")
    response = await create_candidate(client)
    assert response.status_code == 201
    body = response.json()
    assert (body["email"], body["phone"]) == ("ann@x.test", "0917")
    fetched = await client.get(f"/api/candidates/{body['id']}")
    assert fetched.json()["email"] == "ann@x.test"


async def test_duplicate_candidate_email_409_with_id(login_as: LoginAs) -> None:
    """A case-insensitive duplicate email answers 409 with the existing candidate id."""
    client = await login_as("recruiter")
    first = (await create_candidate(client, "Ann@X.test")).json()
    second = await create_candidate(client, "ann@x.TEST")
    assert (second.status_code, error_code(second)) == (409, "candidate.duplicate")
    assert second.json()["error"]["details"]["candidate_id"] == first["id"]


async def test_same_email_allowed_in_other_org(login_as: LoginAs, org_users: OrgUsers) -> None:
    """Uniqueness is per org."""
    first = await create_candidate(await login_as("recruiter"))
    second = await create_candidate(await login_as("recruiter", org="b"))
    assert (first.status_code, second.status_code) == (201, 201)


async def test_viewer_cannot_create_candidate(login_as: LoginAs) -> None:
    """viewer lacks candidate.create."""
    response = await create_candidate(await login_as("viewer"))
    assert (response.status_code, error_code(response)) == (403, "authz.missing_permission")


async def attach_candidate_to_deped_job(
    owner_engine: AsyncEngine, jobs: SeededJobs, candidate_id: str
) -> None:
    """Insert an application of the candidate on the DepEd job."""
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(jobs.org_id)}
        )
        await connection.execute(
            text(
                "INSERT INTO applications (org_id, job_id, candidate_id, pipeline_version_id, "
                "current_stage_key) VALUES (:o, :j, :c, :v, 'applied')"
            ),
            {
                "o": jobs.org_id,
                "j": jobs.deped_job_id,
                "c": candidate_id,
                "v": jobs.deped_version_id,
            },
        )


async def test_sensitive_fields_hidden_without_permission(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """An assigned evaluator sees the candidate with email and phone null."""
    candidate_id = (await create_candidate(await login_as("recruiter"))).json()["id"]
    await attach_candidate_to_deped_job(owner_engine, jobs_a, candidate_id)
    evaluator = await login_as("evaluator")
    response = await evaluator.get(f"/api/candidates/{candidate_id}")
    assert response.status_code == 200
    body = response.json()
    assert (body["email"], body["phone"], body["full_name"]) == (None, None, "Ann Cruz")


async def test_candidate_view_assigned_scope(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """assigned = an application on a job whose team has the user; otherwise out_of_scope."""
    candidate_id = (await create_candidate(await login_as("recruiter"))).json()["id"]
    evaluator = await login_as("evaluator")
    outside = await evaluator.get(f"/api/candidates/{candidate_id}")
    assert (outside.status_code, error_code(outside)) == (403, "authz.out_of_scope")
    await attach_candidate_to_deped_job(owner_engine, jobs_a, candidate_id)
    assert (await evaluator.get(f"/api/candidates/{candidate_id}")).status_code == 200


async def test_other_org_candidate_is_404(login_as: LoginAs) -> None:
    """Another org's candidate is invisible."""
    candidate_id = (await create_candidate(await login_as("recruiter", org="b"))).json()["id"]
    response = await (await login_as("owner")).get(f"/api/candidates/{candidate_id}")
    assert (response.status_code, error_code(response)) == (404, "resource.not_found")


async def test_candidate_view_own_scope(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """own = created_by: the creator opens the candidate, another user is out_of_scope."""
    await set_grant_scope(owner_engine, jobs_a.org_id, "recruiter", "candidate.view", "own")
    owner_made = (await create_candidate(await login_as("owner"))).json()["id"]
    recruiter = await login_as("recruiter")
    outside = await recruiter.get(f"/api/candidates/{owner_made}")
    assert (outside.status_code, error_code(outside)) == (403, "authz.out_of_scope")
    own = (await create_candidate(recruiter, email="mine@x.test")).json()["id"]
    assert (await recruiter.get(f"/api/candidates/{own}")).status_code == 200
