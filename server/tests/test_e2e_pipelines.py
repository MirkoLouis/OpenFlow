"""End-to-end: both seed pipelines driven through the HTTP API, and the seed-demo command."""

import asyncio
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from typer.testing import CliRunner

from openflow.cli import app
from openflow.core.errors import AppError
from openflow.services.demo import seed_demo
from openflow.services.orgs import create_org
from tests.actions.test_notify_role import make_worker
from tests.conftest import LoginAs, OrgUsers, SeededJobs
from tests.worker.test_runner import owner_sql

QUALIFIED_CRITERIA = {
    key: {"status": "QUALIFIED", "reason": ""}
    for key in ("education", "training", "experience", "eligibility")
}
ASSESSMENT_ANSWERS = {
    key: 4
    for key in (
        "education",
        "training",
        "experience",
        "performance",
        "demo_teaching",
        "interview",
        "potential",
    )
}


def error_code(response: httpx.Response) -> str:
    """The error envelope's code."""
    return response.json()["error"]["code"]


async def create_applicant(
    recruiter: httpx.AsyncClient, job_id: UUID, email: str
) -> tuple[str, int]:
    """Recruiter creates a candidate and applies them; returns (application id, version)."""
    candidate = await recruiter.post("/api/candidates", json={"full_name": "Eve", "email": email})
    assert candidate.status_code == 201, candidate.text
    application = await recruiter.post(
        "/api/applications",
        json={"job_id": str(job_id), "candidate_id": candidate.json()["id"]},
    )
    assert application.status_code == 201, application.text
    return application.json()["id"], application.json()["version"]


async def submit(
    client: httpx.AsyncClient, application_id: str, stage_key: str, data: dict[str, Any]
) -> None:
    """Submit the stage form and require success."""
    response = await client.post(
        f"/api/applications/{application_id}/submissions",
        json={"stage_key": stage_key, "data": data},
    )
    assert response.status_code == 201, response.text


async def move(
    client: httpx.AsyncClient,
    application_id: str,
    to_stage: str,
    version: int,
    **extra: Any,
) -> httpx.Response:
    """POST a move request."""
    return await client.post(
        f"/api/applications/{application_id}/moves",
        json={"to_stage": to_stage, "expected_version": version, **extra},
    )


async def advance(
    client: httpx.AsyncClient, application_id: str, to_stage: str, version: int
) -> int:
    """Move successfully and return the new version."""
    response = await move(client, application_id, to_stage, version)
    assert response.status_code == 200, response.text
    return response.json()["version"]


async def test_deped_applicant_to_hired(
    login_as: LoginAs, jobs_a: SeededJobs, org_users: OrgUsers
) -> None:
    """Applied to hired through every DepEd stage: six history rows and version 6."""
    recruiter = await login_as("recruiter")
    evaluator = await login_as("evaluator")
    hr_admin = await login_as("hr_admin")
    manager = await login_as("hiring_manager")
    application_id, version = await create_applicant(recruiter, jobs_a.deped_job_id, "e@c.test")
    version = await advance(recruiter, application_id, "initial_eval", version)
    await submit(evaluator, application_id, "initial_eval", {"criteria": QUALIFIED_CRITERIA})
    # Only hr_admin / evaluator may leave initial_eval, and the evaluator cannot move.
    version = await advance(hr_admin, application_id, "assessment", version)
    await submit(evaluator, application_id, "assessment", ASSESSMENT_ANSWERS)
    version = await advance(manager, application_id, "ranking", version)
    await submit(evaluator, application_id, "ranking", {"rank": 1})
    version = await advance(manager, application_id, "appointment", version)
    version = await advance(manager, application_id, "hired", version)
    assert version == 6
    detail = (await hr_admin.get(f"/api/applications/{application_id}")).json()
    assert detail["current_stage_key"] == "hired"
    assert [row["to_stage"] for row in detail["history"]] == [
        "applied",
        "initial_eval",
        "assessment",
        "ranking",
        "appointment",
        "hired",
    ]
    assert detail["history"][3]["actor"]["id"] == str(org_users[("a", "hiring_manager")].user_id)
    assert detail["allowed_moves"] == []
    assert detail["current_form"] is None


async def test_deped_disqualified_blocked_then_rejected(
    login_as: LoginAs, jobs_a: SeededJobs
) -> None:
    """A DISQUALIFIED criterion blocks the gate; rejecting with a reason ends the application."""
    recruiter = await login_as("recruiter")
    evaluator = await login_as("evaluator")
    hr_admin = await login_as("hr_admin")
    application_id, version = await create_applicant(recruiter, jobs_a.deped_job_id, "d@c.test")
    version = await advance(recruiter, application_id, "initial_eval", version)
    criteria = {
        **QUALIFIED_CRITERIA,
        "eligibility": {"status": "DISQUALIFIED", "reason": "No licence"},
    }
    await submit(evaluator, application_id, "initial_eval", {"criteria": criteria})
    blocked = await move(hr_admin, application_id, "assessment", version)
    assert blocked.status_code == 422
    assert error_code(blocked) == "move.gate_failed"
    assert blocked.json()["error"]["details"]["reasons"]
    rejected = await move(
        hr_admin, application_id, "not_selected", version, reason="Failed eligibility"
    )
    assert rejected.status_code == 200, rejected.text
    detail = (await hr_admin.get(f"/api/applications/{application_id}")).json()
    assert detail["current_stage_key"] == "not_selected"
    assert detail["history"][-1]["reason"] == "Failed eligibility"


async def put_tech_team(hr_admin: httpx.AsyncClient, job_id: UUID, org_users: OrgUsers) -> None:
    """Put the evaluator and hiring manager on the tech job's team."""
    response = await hr_admin.put(
        f"/api/jobs/{job_id}/team",
        json={
            "user_ids": [
                str(org_users[("a", "evaluator")].user_id),
                str(org_users[("a", "hiring_manager")].user_id),
            ]
        },
    )
    assert response.status_code == 200, response.text


async def reach_interview_loop(
    recruiter: httpx.AsyncClient, evaluator: httpx.AsyncClient, job_id: UUID, email: str
) -> tuple[str, int]:
    """Drive a new tech applicant through the three screens into interview_loop."""
    application_id, version = await create_applicant(recruiter, job_id, email)
    version = await advance(recruiter, application_id, "app_review", version)
    await submit(evaluator, application_id, "app_review", {"decision": {"status": "QUALIFIED"}})
    version = await advance(recruiter, application_id, "recruiter_screen", version)
    await submit(
        evaluator, application_id, "recruiter_screen", {"communication": 4, "motivation": 4}
    )
    version = await advance(recruiter, application_id, "tech_screen", version)
    await submit(
        evaluator, application_id, "tech_screen", {"problem_solving": 4, "code_quality": 4}
    )
    version = await advance(recruiter, application_id, "interview_loop", version)
    return application_id, version


async def test_tech_applicant_to_hired(
    login_as: LoginAs, jobs_a: SeededJobs, org_users: OrgUsers
) -> None:
    """Two interviewers averaging 4 pass the loop; debrief hire leads to hired."""
    recruiter = await login_as("recruiter")
    evaluator = await login_as("evaluator")
    manager = await login_as("hiring_manager")
    await put_tech_team(await login_as("hr_admin"), jobs_a.tech_job_id, org_users)
    application_id, version = await reach_interview_loop(
        recruiter, evaluator, jobs_a.tech_job_id, "t@c.test"
    )
    await submit(evaluator, application_id, "interview_loop", {"score": 4})
    await submit(manager, application_id, "interview_loop", {"score": 4})
    version = await advance(manager, application_id, "debrief", version)
    await submit(manager, application_id, "debrief", {"recommendation": "hire"})
    version = await advance(manager, application_id, "offer", version)
    version = await advance(manager, application_id, "hired", version)
    detail = (await manager.get(f"/api/applications/{application_id}")).json()
    assert detail["current_stage_key"] == "hired"
    assert len(detail["history"]) == 8


async def test_tech_single_interviewer_blocked(
    login_as: LoginAs, jobs_a: SeededJobs, org_users: OrgUsers
) -> None:
    """One interviewer fails the count>=2 gate; the second one lets it pass."""
    recruiter = await login_as("recruiter")
    evaluator = await login_as("evaluator")
    manager = await login_as("hiring_manager")
    await put_tech_team(await login_as("hr_admin"), jobs_a.tech_job_id, org_users)
    application_id, version = await reach_interview_loop(
        recruiter, evaluator, jobs_a.tech_job_id, "s@c.test"
    )
    await submit(evaluator, application_id, "interview_loop", {"score": 5})
    blocked = await move(manager, application_id, "debrief", version)
    assert blocked.status_code == 422
    assert error_code(blocked) == "move.gate_failed"
    await submit(manager, application_id, "interview_loop", {"score": 4})
    assert (await move(manager, application_id, "debrief", version)).status_code == 200


async def test_tech_low_scores_blocked_then_rejected(
    login_as: LoginAs, jobs_a: SeededJobs, org_users: OrgUsers
) -> None:
    """Two interviewers averaging below 3.5 fail the gate; the hiring manager rejects."""
    recruiter = await login_as("recruiter")
    evaluator = await login_as("evaluator")
    manager = await login_as("hiring_manager")
    await put_tech_team(await login_as("hr_admin"), jobs_a.tech_job_id, org_users)
    application_id, version = await reach_interview_loop(
        recruiter, evaluator, jobs_a.tech_job_id, "l@c.test"
    )
    await submit(evaluator, application_id, "interview_loop", {"score": 3})
    await submit(manager, application_id, "interview_loop", {"score": 3})
    blocked = await move(manager, application_id, "debrief", version)
    assert error_code(blocked) == "move.gate_failed"
    rejected = await move(manager, application_id, "not_selected", version, reason="Weak loop")
    assert rejected.status_code == 200, rejected.text


# Tables count_rows may read; the name is interpolated, so only these literals are accepted.
COUNTABLE_TABLES = frozenset(
    {"candidates", "applications", "jobs", "job_team", "stage_transitions", "users"}
)


async def count_rows(
    owner_engine: AsyncEngine,
    slug: str,
    table: str,
    where: str = "true",
    **params: object,
) -> int:
    """Rows of an org-scoped table for the org with the slug (owner session, tenant bound).

    `table` must be in COUNTABLE_TABLES; `where` is fixed SQL text whose values arrive as
    bind parameters (`:name` with keyword arguments), never interpolated.
    """
    assert table in COUNTABLE_TABLES, table
    async with owner_engine.begin() as connection:
        org_id = (
            # orgs is RLS-hidden without a tenant, so find the org through its owner's login.
            await connection.execute(
                text("SELECT org_id FROM auth_find_user(:e)"), {"e": f"owner@{slug}.test"}
            )
        ).scalar_one()
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_id)}
        )
        result = await connection.execute(
            text(f"SELECT count(*) FROM {table} WHERE {where}"), params
        )
        return result.scalar_one()


async def test_seed_demo_runs_once(
    cli_database_env: None, owner_engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    """seed-demo builds two orgs through the services and refuses a second run."""
    runner = CliRunner()
    # The CLI runs its own event loop, so it cannot start inside this running one.
    first = await asyncio.to_thread(runner.invoke, app, ["seed-demo"])
    assert first.exit_code == 0, first.output
    password_lines = [line for line in first.stdout.splitlines() if line.startswith("Password:")]
    assert len(password_lines) == 1
    password = password_lines[0].partition(":")[2].strip()
    for slug in ("demo-a", "demo-b"):
        assert await count_rows(owner_engine, slug, "candidates") == 12
        assert await count_rows(owner_engine, slug, "applications") == 12
        assert await count_rows(owner_engine, slug, "jobs") == 2
        hired = await count_rows(
            owner_engine, slug, "applications", "current_stage_key = :stage", stage="hired"
        )
        assert hired >= 1
        # Real transitions: more than the single initial row per application.
        assert await count_rows(owner_engine, slug, "stage_transitions") > 12
        # Team split: evaluator and hiring manager on the DepEd job, the evaluator on the Tech
        # job; the second evaluator is on no team.
        team_of = "job_id IN (SELECT id FROM jobs WHERE title LIKE :prefix)"
        assert await count_rows(owner_engine, slug, "job_team") == 3
        assert await count_rows(owner_engine, slug, "job_team", team_of, prefix="Tech%") == 1
        deped_members = await count_rows(
            owner_engine,
            slug,
            "job_team",
            team_of
            + " AND user_id IN (SELECT id FROM users WHERE username IN (:evaluator, :manager))",
            prefix="DepEd%",
            evaluator=f"evaluator@{slug}.test",
            manager=f"hiring_manager@{slug}.test",
        )
        assert deped_members == 2
    # The printed password logs the generated users in.
    login = await client.post(
        "/api/auth/login", json={"username": "recruiter@demo-a.test", "password": password}
    )
    assert login.status_code == 200, login.text
    second = await asyncio.to_thread(runner.invoke, app, ["seed-demo"])
    assert second.exit_code == 5
    assert "demo-a" in second.stderr
    assert "Traceback" not in second.output


async def test_demo_tech_team_evaluator_is_notified(
    cli_database_env: None, owner_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    """The worker tells the Tech team's evaluator about Yuki; the one off the team hears nothing."""
    result = await asyncio.to_thread(CliRunner().invoke, app, ["seed-demo"])
    assert result.exit_code == 0, result.output
    assert "evaluator2@demo-a.test" in result.stdout
    await make_worker(app_engine).drain()
    async with owner_engine.begin() as connection:
        org_id = (
            await connection.execute(
                text("SELECT org_id FROM auth_find_user(:e)"), {"e": "evaluator@demo-a.test"}
            )
        ).scalar_one()
    rows = await owner_sql(
        owner_engine,
        org_id,
        "SELECT users.username, notifications.title FROM notifications "
        "JOIN users ON users.id = notifications.user_id",
    )
    assert [(row.username, row.title) for row in rows] == [
        ("evaluator@demo-a.test", "Yuki Tanaka entered Interview loop")
    ]


async def test_seed_demo_uses_given_password(
    cli_database_env: None, client: httpx.AsyncClient
) -> None:
    """--password is used as given, printed, and logs the demo users in."""
    runner = CliRunner()
    result = await asyncio.to_thread(
        runner.invoke, app, ["seed-demo", "--password", "openflow-demo"]
    )
    assert result.exit_code == 0, result.output
    assert "Password: openflow-demo" in result.stdout
    login = await client.post(
        "/api/auth/login", json={"username": "recruiter@demo-a.test", "password": "openflow-demo"}
    )
    assert login.status_code == 200, login.text


async def test_seed_demo_reads_password_from_env(
    cli_database_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DEMO_PASSWORD supplies the password when --password is absent."""
    monkeypatch.setenv("DEMO_PASSWORD", "openflow-demo")
    runner = CliRunner()
    result = await asyncio.to_thread(runner.invoke, app, ["seed-demo"])
    assert result.exit_code == 0, result.output
    assert "Password: openflow-demo" in result.stdout


async def test_seed_demo_if_missing_is_idempotent(
    cli_database_env: None, owner_engine: AsyncEngine
) -> None:
    """A second --if-missing run exits 0, says so, and does not seed twice."""
    runner = CliRunner()
    args = ["seed-demo", "--if-missing", "--password", "openflow-demo"]
    first = await asyncio.to_thread(runner.invoke, app, args)
    second = await asyncio.to_thread(runner.invoke, app, args)
    assert first.exit_code == 0, first.output
    assert second.exit_code == 0, second.output
    assert "Demo data already present" in second.stdout
    assert await count_rows(owner_engine, "demo-a", "candidates") == 12


async def test_seed_demo_rejects_short_password(
    cli_database_env: None, owner_engine: AsyncEngine
) -> None:
    """A too-short password exits 2 (validation) before anything is written."""
    runner = CliRunner()
    result = await asyncio.to_thread(runner.invoke, app, ["seed-demo", "--password", "short"])
    assert result.exit_code == 2
    assert "at least 8 characters" in result.output
    async with owner_engine.begin() as connection:
        found = await connection.execute(
            text("SELECT org_id FROM auth_find_user(:e)"), {"e": "owner@demo-a.test"}
        )
        assert found.first() is None


async def test_seed_demo_maps_a_taken_demo_username_to_demo_exists(
    owner_session: AsyncSession,
) -> None:
    """A demo username already taken under another slug gives the same demo_exists error."""
    await create_org(
        owner_session,
        name="Squatter",
        slug="squatter",
        owner_username="owner@demo-a.test",
        owner_password="correct horse",
        owner_display_name="S",
    )
    with pytest.raises(AppError) as raised:
        await seed_demo(owner_session)
    assert raised.value.code == "demo.exists"
    assert "demo-a" in raised.value.message
