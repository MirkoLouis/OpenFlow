"""Job routes: scoped listing, creation, status transitions, team replacement, versions."""

from uuid import uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import LoginAs, OrgUsers, SeededJobs


def error_code(response: httpx.Response) -> str:
    """The error envelope's code."""
    return response.json()["error"]["code"]


def new_job_body(version_id: object) -> dict[str, object]:
    """A valid POST /api/jobs body."""
    return {
        "title": "Nurse",
        "department": "Health",
        "location": "Manila",
        "headcount": 2,
        "pipeline_version_id": str(version_id),
    }


async def test_evaluator_sees_only_assigned_jobs(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """The evaluator lists and opens only the job whose team contains them."""
    client = await login_as("evaluator")
    listing = await client.get("/api/jobs")
    assert listing.status_code == 200
    assert [job["id"] for job in listing.json()] == [str(jobs_a.deped_job_id)]
    assert (await client.get(f"/api/jobs/{jobs_a.deped_job_id}")).status_code == 200
    outside = await client.get(f"/api/jobs/{jobs_a.tech_job_id}")
    assert (outside.status_code, error_code(outside)) == (403, "out_of_scope")


async def test_recruiter_sees_all_jobs(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """An all-scope role lists every job of its org, and only its org."""
    client = await login_as("recruiter")
    ids = {job["id"] for job in (await client.get("/api/jobs")).json()}
    assert ids == {str(jobs_a.deped_job_id), str(jobs_a.tech_job_id)}


async def test_other_org_job_is_404(
    login_as: LoginAs, jobs_a: SeededJobs, jobs_b: SeededJobs
) -> None:
    """Another org's job is invisible: 404 not_found."""
    client = await login_as("owner")
    response = await client.get(f"/api/jobs/{jobs_b.deped_job_id}")
    assert (response.status_code, error_code(response)) == (404, "not_found")


async def test_hiring_manager_cannot_create_job(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """hiring_manager lacks job.create."""
    client = await login_as("hiring_manager")
    response = await client.post("/api/jobs", json=new_job_body(jobs_a.deped_version_id))
    assert (response.status_code, error_code(response)) == (403, "missing_permission")


async def test_create_job_starts_draft_and_audits(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """A created job is draft, pinned to the chosen version, with an audit row."""
    client = await login_as("recruiter")
    response = await client.post("/api/jobs", json=new_job_body(jobs_a.tech_version_id))
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "draft"
    assert body["pipeline_version_id"] == str(jobs_a.tech_version_id)
    assert body["created_by"] == str(org_users[("a", "recruiter")].user_id)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(jobs_a.org_id)}
        )
        count = (
            await connection.execute(
                text("SELECT count(*) FROM audit_log WHERE action = 'job.create'")
            )
        ).scalar_one()
    assert count == 1


async def test_create_job_rejects_unknown_and_other_org_version(
    login_as: LoginAs, jobs_a: SeededJobs, jobs_b: SeededJobs
) -> None:
    """A version id the org cannot see is 422 unknown_pipeline_version."""
    client = await login_as("recruiter")
    for version_id in (uuid4(), jobs_b.deped_version_id):
        response = await client.post("/api/jobs", json=new_job_body(version_id))
        assert (response.status_code, error_code(response)) == (422, "unknown_pipeline_version")


async def test_job_status_transition_rules(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """draft->open->closed->open pass; draft->closed is 422 invalid_status_transition."""
    client = await login_as("recruiter")
    created = (await client.post("/api/jobs", json=new_job_body(jobs_a.deped_version_id))).json()
    url = f"/api/jobs/{created['id']}"
    rejected = await client.patch(url, json={"status": "closed"})
    assert (rejected.status_code, error_code(rejected)) == (422, "invalid_status_transition")
    for status in ("open", "closed", "open"):
        response = await client.patch(url, json={"status": status})
        assert (response.status_code, response.json()["status"]) == (200, status)
    back = await client.patch(url, json={"status": "draft"})
    assert error_code(back) == "invalid_status_transition"


async def test_patch_status_needs_close_reopen(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine, org_users: OrgUsers
) -> None:
    """A role with job.edit but not job.close_reopen can edit fields, not status."""
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(jobs_a.org_id)}
        )
        await connection.execute(
            text(
                "DELETE FROM role_grants WHERE permission_key = 'job.close_reopen' AND role_id = "
                "(SELECT id FROM roles WHERE key = 'recruiter')"
            )
        )
    client = await login_as("recruiter")
    url = f"/api/jobs/{jobs_a.deped_job_id}"
    edited = await client.patch(url, json={"title": "Teacher I (rev)"})
    assert (edited.status_code, edited.json()["title"]) == (200, "Teacher I (rev)")
    denied = await client.patch(url, json={"status": "closed"})
    assert (denied.status_code, error_code(denied)) == (403, "missing_permission")


async def test_patch_without_job_edit_is_403(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """An evaluator has no job.edit."""
    client = await login_as("evaluator")
    response = await client.patch(f"/api/jobs/{jobs_a.deped_job_id}", json={"title": "x"})
    assert (response.status_code, error_code(response)) == (403, "missing_permission")


async def test_replace_team_and_visibility(
    login_as: LoginAs, jobs_a: SeededJobs, org_users: OrgUsers
) -> None:
    """PUT replaces the set; the evaluator then sees the Tech job and loses the DepEd job."""
    admin = await login_as("hr_admin")
    evaluator_id = str(org_users[("a", "evaluator")].user_id)
    response = await admin.put(
        f"/api/jobs/{jobs_a.tech_job_id}/team", json={"user_ids": [evaluator_id]}
    )
    assert (response.status_code, response.json()["user_ids"]) == (200, [evaluator_id])
    swapped = await admin.put(f"/api/jobs/{jobs_a.deped_job_id}/team", json={"user_ids": []})
    assert swapped.json()["user_ids"] == []
    evaluator = await login_as("evaluator")
    ids = [job["id"] for job in (await evaluator.get("/api/jobs")).json()]
    assert ids == [str(jobs_a.tech_job_id)]


async def test_team_rejects_unknown_and_other_org_users(
    login_as: LoginAs, jobs_a: SeededJobs, org_users: OrgUsers
) -> None:
    """Users outside the org are 422 unknown_users naming them."""
    admin = await login_as("hr_admin")
    stranger = str(org_users[("b", "evaluator")].user_id)
    missing = str(uuid4())
    response = await admin.put(
        f"/api/jobs/{jobs_a.deped_job_id}/team", json={"user_ids": [stranger, missing]}
    )
    assert (response.status_code, error_code(response)) == (422, "unknown_users")
    assert sorted(response.json()["error"]["details"]["user_ids"]) == sorted([stranger, missing])


async def test_team_needs_manage_team(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """hiring_manager has no job.manage_team."""
    client = await login_as("hiring_manager")
    response = await client.put(f"/api/jobs/{jobs_a.deped_job_id}/team", json={"user_ids": []})
    assert (response.status_code, error_code(response)) == (403, "missing_permission")


async def test_pipeline_version_returns_definition_and_forms(
    login_as: LoginAs, jobs_a: SeededJobs, jobs_b: SeededJobs
) -> None:
    """The version endpoint returns the aliased definition and forms; other orgs get 404."""
    client = await login_as("viewer")
    response = await client.get(f"/api/pipeline-versions/{jobs_a.deped_version_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(jobs_a.deped_version_id)
    assert body["definition"]["schema_version"] == 1
    assert body["forms"]
    assert set(body["forms"][0]) == {"key", "title", "json_schema", "ui_schema"}
    other = await client.get(f"/api/pipeline-versions/{jobs_b.deped_version_id}")
    assert (other.status_code, error_code(other)) == (404, "not_found")
    evaluator = await login_as("evaluator")
    denied = await evaluator.get(f"/api/pipeline-versions/{jobs_a.deped_version_id}")
    assert error_code(denied) == "missing_permission"
