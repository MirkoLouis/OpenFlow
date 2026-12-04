"""Job routes: scoped listing, creation, status transitions, team replacement, versions."""

import asyncio
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import (
    LoginAs,
    OrgUsers,
    SeededJobs,
    assert_still_blocked,
    job_row_locked,
    set_grant_scope,
)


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
    assert (outside.status_code, error_code(outside)) == (403, "authz.out_of_scope")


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
    assert (response.status_code, error_code(response)) == (404, "resource.not_found")


async def test_hiring_manager_cannot_create_job(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """hiring_manager lacks job.create."""
    client = await login_as("hiring_manager")
    response = await client.post("/api/jobs", json=new_job_body(jobs_a.deped_version_id))
    assert (response.status_code, error_code(response)) == (403, "authz.missing_permission")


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
        assert (response.status_code, error_code(response)) == (422, "job.unknown_pipeline_version")


async def test_job_status_transition_rules(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """draft->open->closed->open pass; draft->closed is 422 invalid_status_transition."""
    client = await login_as("recruiter")
    created = (await client.post("/api/jobs", json=new_job_body(jobs_a.deped_version_id))).json()
    url = f"/api/jobs/{created['id']}"
    rejected = await client.patch(url, json={"status": "closed"})
    assert (rejected.status_code, error_code(rejected)) == (422, "job.invalid_status_transition")
    for status in ("open", "closed", "open"):
        response = await client.patch(url, json={"status": status})
        assert (response.status_code, response.json()["status"]) == (200, status)
    back = await client.patch(url, json={"status": "draft"})
    assert error_code(back) == "job.invalid_status_transition"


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
    assert (denied.status_code, error_code(denied)) == (403, "authz.missing_permission")


async def test_patch_without_job_edit_is_403(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """An evaluator has no job.edit."""
    client = await login_as("evaluator")
    response = await client.patch(f"/api/jobs/{jobs_a.deped_job_id}", json={"title": "x"})
    assert (response.status_code, error_code(response)) == (403, "authz.missing_permission")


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
    assert (response.status_code, error_code(response)) == (422, "job.unknown_users")
    assert sorted(response.json()["error"]["details"]["user_ids"]) == sorted([stranger, missing])


async def test_team_needs_manage_team(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """hiring_manager has no job.manage_team."""
    client = await login_as("hiring_manager")
    response = await client.put(f"/api/jobs/{jobs_a.deped_job_id}/team", json={"user_ids": []})
    assert (response.status_code, error_code(response)) == (403, "authz.missing_permission")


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
    assert (other.status_code, error_code(other)) == (404, "resource.not_found")
    evaluator = await login_as("evaluator")
    denied = await evaluator.get(f"/api/pipeline-versions/{jobs_a.deped_version_id}")
    assert error_code(denied) == "authz.missing_permission"


async def test_patch_out_of_scope_job_is_403_and_other_org_404(
    login_as: LoginAs, jobs_a: SeededJobs, jobs_b: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """With job.edit limited to assigned jobs, a job off the team is 403, another org's 404."""
    await set_grant_scope(owner_engine, jobs_a.org_id, "recruiter", "job.edit", "assigned")
    client = await login_as("recruiter")
    outside = await client.patch(f"/api/jobs/{jobs_a.deped_job_id}", json={"title": "x"})
    assert (outside.status_code, error_code(outside)) == (403, "authz.out_of_scope")
    foreign = await client.patch(f"/api/jobs/{jobs_b.deped_job_id}", json={"title": "x"})
    assert (foreign.status_code, error_code(foreign)) == (404, "resource.not_found")


async def test_replace_team_out_of_scope_job_is_403_and_other_org_404(
    login_as: LoginAs, jobs_a: SeededJobs, jobs_b: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """With job.manage_team limited to assigned jobs, PUT on an unassigned job is 403."""
    await set_grant_scope(owner_engine, jobs_a.org_id, "recruiter", "job.manage_team", "assigned")
    client = await login_as("recruiter")
    outside = await client.put(f"/api/jobs/{jobs_a.deped_job_id}/team", json={"user_ids": []})
    assert (outside.status_code, error_code(outside)) == (403, "authz.out_of_scope")
    foreign = await client.put(f"/api/jobs/{jobs_b.deped_job_id}/team", json={"user_ids": []})
    assert (foreign.status_code, error_code(foreign)) == (404, "resource.not_found")


async def test_status_change_checks_close_reopen_scope(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """job.edit (all) still cannot change status of a job outside job.close_reopen's scope."""
    await set_grant_scope(owner_engine, jobs_a.org_id, "recruiter", "job.close_reopen", "assigned")
    client = await login_as("recruiter")
    url = f"/api/jobs/{jobs_a.deped_job_id}"
    # Field edits only need job.edit, which covers the job.
    assert (await client.patch(url, json={"title": "Edited"})).status_code == 200
    denied = await client.patch(url, json={"status": "closed"})
    assert (denied.status_code, error_code(denied)) == (403, "authz.out_of_scope")


@pytest.mark.parametrize("title", ["", "   ", "\t\n"])
async def test_blank_titles_rejected(login_as: LoginAs, jobs_a: SeededJobs, title: str) -> None:
    """Empty and whitespace-only titles are 422 on create and on patch."""
    client = await login_as("recruiter")
    created = await client.post(
        "/api/jobs", json={**new_job_body(jobs_a.deped_version_id), "title": title}
    )
    assert (created.status_code, error_code(created)) == (422, "request.validation_error")
    patched = await client.patch(f"/api/jobs/{jobs_a.deped_job_id}", json={"title": title})
    assert (patched.status_code, error_code(patched)) == (422, "request.validation_error")


async def test_title_is_stripped(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """Surrounding whitespace is trimmed before storing."""
    client = await login_as("recruiter")
    response = await client.post(
        "/api/jobs", json={**new_job_body(jobs_a.deped_version_id), "title": "  Nurse  "}
    )
    assert (response.status_code, response.json()["title"]) == (201, "Nurse")


async def test_closes_at_must_not_precede_opens_at(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """closes_at < opens_at is 422 on create, on patch with both, and on a one-sided patch."""
    client = await login_as("recruiter")
    body = {
        **new_job_body(jobs_a.deped_version_id),
        "opens_at": "2026-02-01T00:00:00Z",
        "closes_at": "2026-01-01T00:00:00Z",
    }
    created = await client.post("/api/jobs", json=body)
    assert (created.status_code, error_code(created)) == (422, "request.validation_error")
    # Equal dates are allowed.
    ok = await client.post("/api/jobs", json={**body, "closes_at": "2026-02-01T00:00:00Z"})
    assert ok.status_code == 201
    url = f"/api/jobs/{ok.json()['id']}"
    both = await client.patch(
        url, json={"opens_at": "2026-03-01T00:00:00Z", "closes_at": "2026-02-01T00:00:00Z"}
    )
    assert (both.status_code, error_code(both)) == (422, "request.validation_error")
    # Only closes_at is sent: the service compares it with the stored opens_at.
    one_sided = await client.patch(url, json={"closes_at": "2026-01-15T00:00:00Z"})
    assert (one_sided.status_code, error_code(one_sided)) == (422, "job.invalid_schedule")


async def test_replace_team_waits_for_the_job_row_lock(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """PUT team serializes on the job row, so concurrent replacements cannot collide."""
    client = await login_as("hr_admin")
    async with job_row_locked(owner_engine, jobs_a.org_id, jobs_a.deped_job_id):
        request = asyncio.create_task(
            client.put(f"/api/jobs/{jobs_a.deped_job_id}/team", json={"user_ids": []})
        )
        await assert_still_blocked(request)
    assert (await request).status_code == 200


async def test_naive_datetimes_are_422_not_500(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """Dates without a UTC offset are rejected on create and patch (mixed naive/aware too)."""
    client = await login_as("recruiter")
    body = {**new_job_body(jobs_a.deped_version_id), "opens_at": "2026-01-01T00:00:00"}
    created = await client.post("/api/jobs", json=body)
    assert (created.status_code, error_code(created)) == (422, "request.validation_error")
    mixed = await client.post("/api/jobs", json={**body, "closes_at": "2026-01-02T00:00:00Z"})
    assert (mixed.status_code, error_code(mixed)) == (422, "request.validation_error")
    url = f"/api/jobs/{jobs_a.deped_job_id}"
    patched = await client.patch(url, json={"closes_at": "2026-01-02T00:00:00"})
    assert (patched.status_code, error_code(patched)) == (422, "request.validation_error")
