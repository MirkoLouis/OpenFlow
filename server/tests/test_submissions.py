"""Stage form submissions: validation, check order, upsert per evaluator, filtered reads."""

import asyncio
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import (
    LoginAs,
    OrgUsers,
    SeededJobs,
    seed_application,
)

QUALIFIED_CRITERIA = {
    key: {"status": "QUALIFIED", "reason": ""}
    for key in ("education", "training", "experience", "eligibility")
}
FORM_STAGE = "initial_eval"


def error_code(response: httpx.Response) -> str:
    """The error envelope's code."""
    return response.json()["error"]["code"]


def qualified_body(stage_key: str = FORM_STAGE, **overrides: Any) -> dict[str, Any]:
    """A valid submission body; overrides replace entries of the criteria map."""
    return {"stage_key": stage_key, "data": {"criteria": {**QUALIFIED_CRITERIA, **overrides}}}


async def submit(
    client: httpx.AsyncClient, application_id: UUID, body: dict[str, Any]
) -> httpx.Response:
    """POST a submission."""
    return await client.post(f"/api/applications/{application_id}/submissions", json=body)


async def count_rows(owner_engine: AsyncEngine, org_id: UUID, sql: str) -> list[Any]:
    """Run a read-only query as the owner inside the org's tenant context."""
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_id)}
        )
        return list((await connection.execute(text(sql))).all())


async def test_submit_valid_form(
    login_as: LoginAs, jobs_a: SeededJobs, org_users: OrgUsers, owner_engine: AsyncEngine
) -> None:
    """A valid submission is stored (201) with the item shape and an audit row without data."""
    application_id, version_id = await seed_application(owner_engine, jobs_a, FORM_STAGE)
    client = await login_as("evaluator")
    response = await submit(client, application_id, qualified_body())
    assert response.status_code == 201, response.text
    item = response.json()
    evaluator = org_users[("a", "evaluator")]
    assert item["stage_key"] == FORM_STAGE
    assert item["form_key"] == "deped_qs_eval"
    assert item["evaluator"] == {"id": str(evaluator.user_id), "display_name": "Seeded"}
    assert item["data"] == {"criteria": QUALIFIED_CRITERIA}
    assert item["submitted_at"] and item["updated_at"]
    # The form definition id comes from the pinned version.
    rows = await count_rows(
        owner_engine,
        jobs_a.org_id,
        "SELECT f.pipeline_version_id FROM form_submissions s "
        "JOIN form_definitions f ON f.id = s.form_definition_id",
    )
    assert [row.pipeline_version_id for row in rows] == [version_id]
    audits = await count_rows(
        owner_engine, jobs_a.org_id, "SELECT data FROM audit_log WHERE action = 'evaluation.submit'"
    )
    assert len(audits) == 1
    assert "data" not in audits[0].data and "criteria" not in audits[0].data


async def test_invalid_submission_field_paths(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A disqualification without a reason is 422 with the dotted field path."""
    application_id, _ = await seed_application(owner_engine, jobs_a, FORM_STAGE)
    client = await login_as("evaluator")
    body = qualified_body(education={"status": "DISQUALIFIED"})
    response = await submit(client, application_id, body)
    assert (response.status_code, error_code(response)) == (422, "submission.invalid")
    fields = response.json()["error"]["details"]["fields"]
    assert fields[0]["path"] == "criteria.education.reason"
    assert fields[0]["message"]
    # Nothing was stored.
    assert await count_rows(owner_engine, jobs_a.org_id, "SELECT 1 FROM form_submissions") == []


async def test_submit_for_non_current_stage_rejected(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A stage other than the current one is 422 stage_not_current."""
    application_id, _ = await seed_application(owner_engine, jobs_a, FORM_STAGE)
    client = await login_as("evaluator")
    response = await submit(client, application_id, qualified_body("assessment"))
    assert (response.status_code, error_code(response)) == (422, "submission.stage_not_current")


async def test_stage_without_form_rejected(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """The current stage has no form: 422 stage_has_no_form."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    client = await login_as("evaluator")
    response = await submit(client, application_id, {"stage_key": "applied", "data": {}})
    assert (response.status_code, error_code(response)) == (422, "submission.stage_has_no_form")


async def test_stage_role_not_allowed(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A role outside the stage's allowed_roles is 403 stage_role_not_allowed."""
    application_id, _ = await seed_application(owner_engine, jobs_a, FORM_STAGE)
    client = await login_as("hiring_manager")
    response = await submit(client, application_id, qualified_body())
    assert (response.status_code, error_code(response)) == (403, "authz.stage_role_not_allowed")


async def test_out_of_scope_and_other_org(
    login_as: LoginAs, jobs_a: SeededJobs, jobs_b: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """An unassigned job is 403 out_of_scope; another org's application is 404."""
    tech_application, _ = await seed_application(owner_engine, jobs_a, "applied", tech=True)
    other_org_application, _ = await seed_application(owner_engine, jobs_b, FORM_STAGE)
    client = await login_as("evaluator")
    scoped = await submit(client, tech_application, qualified_body())
    assert (scoped.status_code, error_code(scoped)) == (403, "authz.out_of_scope")
    hidden = await submit(client, other_org_application, qualified_body())
    assert (hidden.status_code, error_code(hidden)) == (404, "resource.not_found")


async def test_resubmit_requires_edit_after_submit(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """The second submit needs edit_after_submit; with it the row is updated in place (200)."""
    application_id, _ = await seed_application(owner_engine, jobs_a, FORM_STAGE)
    evaluator = await login_as("evaluator")
    assert (await submit(evaluator, application_id, qualified_body())).status_code == 201
    denied = await submit(evaluator, application_id, qualified_body())
    assert (denied.status_code, error_code(denied)) == (403, "authz.missing_permission")

    admin = await login_as("hr_admin")
    first = await submit(admin, application_id, qualified_body())
    assert first.status_code == 201
    changed = qualified_body(training={"status": "DISQUALIFIED", "reason": "No certificate"})
    second = await submit(admin, application_id, changed)
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["data"] == changed["data"]
    rows = await count_rows(owner_engine, jobs_a.org_id, "SELECT 1 FROM form_submissions")
    assert len(rows) == 2
    actions = await count_rows(
        owner_engine, jobs_a.org_id, "SELECT action FROM audit_log WHERE action LIKE 'evaluation.%'"
    )
    assert sorted(row.action for row in actions) == [
        "evaluation.submit",
        "evaluation.submit",
        "evaluation.update",
    ]


async def test_concurrent_first_submits_do_not_fail(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """Two simultaneous first submits by one evaluator: one creates, one updates, no 500."""
    application_id, _ = await seed_application(owner_engine, jobs_a, FORM_STAGE)
    admin = await login_as("hr_admin")
    responses = await asyncio.gather(
        submit(admin, application_id, qualified_body()),
        submit(admin, application_id, qualified_body()),
    )
    assert sorted(response.status_code for response in responses) == [200, 201]
    assert len(await count_rows(owner_engine, jobs_a.org_id, "SELECT 1 FROM form_submissions")) == 1


async def test_evaluator_cannot_see_others(
    login_as: LoginAs, jobs_a: SeededJobs, org_users: OrgUsers, owner_engine: AsyncEngine
) -> None:
    """An evaluator reads only their own submission."""
    application_id, _ = await seed_application(owner_engine, jobs_a, FORM_STAGE)
    await submit(await login_as("hr_admin"), application_id, qualified_body())
    evaluator = await login_as("evaluator")
    await submit(evaluator, application_id, qualified_body())
    response = await evaluator.get(f"/api/applications/{application_id}/submissions")
    assert response.status_code == 200, response.text
    items = response.json()
    assert len(items) == 1
    # The one row is the caller's own, not the admin's.
    assert items[0]["evaluator"]["id"] == str(org_users[("a", "evaluator")].user_id)
    assert set(items[0]) == {
        "id",
        "stage_key",
        "form_key",
        "evaluator",
        "data",
        "submitted_at",
        "updated_at",
    }


async def test_hiring_manager_sees_others(
    login_as: LoginAs, jobs_a: SeededJobs, org_users: OrgUsers, owner_engine: AsyncEngine
) -> None:
    """A hiring manager on the job team sees every evaluator's submission, oldest first."""
    application_id, _ = await seed_application(owner_engine, jobs_a, FORM_STAGE)
    await submit(await login_as("evaluator"), application_id, qualified_body())
    await submit(await login_as("hr_admin"), application_id, qualified_body())
    manager = await login_as("hiring_manager")
    response = await manager.get(f"/api/applications/{application_id}/submissions")
    assert response.status_code == 200, response.text
    items = response.json()
    assert [item["evaluator"]["id"] for item in items] == [
        str(org_users[("a", "evaluator")].user_id),
        str(org_users[("a", "hr_admin")].user_id),
    ]


async def test_view_others_scope_limits_rows(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A hiring manager off the job team sees nothing of others (assigned scope)."""
    tech_application, _ = await seed_application(owner_engine, jobs_a, "applied", tech=True)
    manager = await login_as("hiring_manager")
    response = await manager.get(f"/api/applications/{tech_application}/submissions")
    assert (response.status_code, response.json()) == (200, [])


async def test_get_other_org_application_404(
    login_as: LoginAs, jobs_b: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """Another org's application is 404 on read."""
    application_id, _ = await seed_application(owner_engine, jobs_b, FORM_STAGE)
    client = await login_as("evaluator")
    response = await client.get(f"/api/applications/{application_id}/submissions")
    assert (response.status_code, error_code(response)) == (404, "resource.not_found")


async def test_list_without_view_own_is_403(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A role without evaluation.view_own cannot list submissions at all."""
    application_id, _ = await seed_application(owner_engine, jobs_a, FORM_STAGE)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(jobs_a.org_id)}
        )
        await connection.execute(
            text(
                "DELETE FROM role_grants WHERE permission_key = 'evaluation.view_own' AND "
                "role_id = (SELECT id FROM roles WHERE key = 'hiring_manager')"
            )
        )
    client = await login_as("hiring_manager")
    response = await client.get(f"/api/applications/{application_id}/submissions")
    assert (response.status_code, error_code(response)) == (403, "authz.missing_permission")


async def test_evaluator_keeps_own_rows_after_leaving_the_job_team(
    login_as: LoginAs, jobs_a: SeededJobs, org_users: OrgUsers, owner_engine: AsyncEngine
) -> None:
    """GET only checks visibility: an evaluator off the team still reads their own submission."""
    application_id, _ = await seed_application(owner_engine, jobs_a, FORM_STAGE)
    evaluator = await login_as("evaluator")
    assert (await submit(evaluator, application_id, qualified_body())).status_code == 201
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(jobs_a.org_id)}
        )
        await connection.execute(text("DELETE FROM job_team"))
    response = await evaluator.get(f"/api/applications/{application_id}/submissions")
    assert response.status_code == 200, response.text
    assert [item["evaluator"]["id"] for item in response.json()] == [
        str(org_users[("a", "evaluator")].user_id)
    ]


# --- check order with several simultaneous failures (ruling 15) ---


async def test_order_out_of_scope_before_stage_not_current(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """Outside the job's team and naming a non-current stage: out_of_scope wins."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied", tech=True)
    client = await login_as("evaluator")
    response = await submit(client, application_id, qualified_body())
    assert (response.status_code, error_code(response)) == (403, "authz.out_of_scope")


async def test_order_stage_not_current_before_stage_role(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A role off the stage's list naming a non-current stage: stage_not_current wins."""
    application_id, _ = await seed_application(owner_engine, jobs_a, FORM_STAGE)
    client = await login_as("hiring_manager")
    response = await submit(client, application_id, qualified_body("assessment"))
    assert (response.status_code, error_code(response)) == (422, "submission.stage_not_current")


async def test_order_stage_role_before_body_validation(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A role off the stage's list sending an invalid body: stage_role_not_allowed wins."""
    application_id, _ = await seed_application(owner_engine, jobs_a, FORM_STAGE)
    client = await login_as("hiring_manager")
    body = qualified_body(education={"status": "DISQUALIFIED"})
    response = await submit(client, application_id, body)
    assert (response.status_code, error_code(response)) == (403, "authz.stage_role_not_allowed")


async def test_order_body_validation_before_edit_permission(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A resubmit without edit_after_submit and with an invalid body: invalid_submission wins."""
    application_id, _ = await seed_application(owner_engine, jobs_a, FORM_STAGE)
    evaluator = await login_as("evaluator")
    assert (await submit(evaluator, application_id, qualified_body())).status_code == 201
    body = qualified_body(education={"status": "DISQUALIFIED"})
    response = await submit(evaluator, application_id, body)
    assert (response.status_code, error_code(response)) == (422, "submission.invalid")


async def test_out_of_scope_caller_does_not_lock_the_application(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A rejected out-of-scope submit returns while another transaction holds the row lock."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied", tech=True)
    client = await login_as("evaluator")
    async with owner_engine.connect() as connection, connection.begin():
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(jobs_a.org_id)}
        )
        await connection.execute(
            text("SELECT id FROM applications WHERE id = :a FOR UPDATE"), {"a": application_id}
        )
        request = asyncio.create_task(submit(client, application_id, qualified_body()))
        done, _ = await asyncio.wait({request}, timeout=3)
        # It must finish (403) without waiting for the lock held above.
        assert done, "the out-of-scope request blocked on the row lock"
    assert (request.result().status_code, error_code(request.result())) == (
        403,
        "authz.out_of_scope",
    )
