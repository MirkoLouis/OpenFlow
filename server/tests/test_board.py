"""Job board and application detail: columns, scope, days in stage, masking, allowed moves."""

from uuid import UUID, uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from tests.conftest import LoginAs, OrgUsers, SeededJobs, seed_application, set_grant_scope

DEPED_STAGE_KEYS = [
    "applied",
    "initial_eval",
    "assessment",
    "ranking",
    "waitlist",
    "appointment",
    "hired",
    "not_selected",
    "withdrawn",
]


def error_code(response: httpx.Response) -> str:
    """The error envelope's code."""
    return response.json()["error"]["code"]


async def backdate_transitions(
    owner_engine: AsyncEngine, org_id: UUID, application_id: UUID, days: int
) -> None:
    """Shift every transition of the application into the past (owner bypass for setup only)."""
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_id)}
        )
        # The table is append-only for the app role; the owner may still adjust fixtures.
        await connection.execute(
            text(
                "UPDATE stage_transitions SET at = now() - make_interval(days => :d) "
                "WHERE application_id = :a"
            ),
            {"d": days, "a": application_id},
        )


async def test_board_columns_in_definition_order(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """Columns: applied, definition stages in order, then the three terminals; cards by stage."""
    first, _ = await seed_application(owner_engine, jobs_a, "initial_eval")
    client = await login_as("recruiter")
    response = await client.get(f"/api/jobs/{jobs_a.deped_job_id}/board")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [column["stage_key"] for column in body["columns"]] == DEPED_STAGE_KEYS
    assert body["job"]["id"] == str(jobs_a.deped_job_id)
    by_key = {column["stage_key"]: column for column in body["columns"]}
    assert by_key["applied"]["milestone"] == "applied"
    assert by_key["initial_eval"]["name"] == "Initial evaluation"
    assert by_key["initial_eval"]["milestone"] == "screening"
    assert by_key["hired"]["name"] == "Hired"
    assert by_key["not_selected"]["milestone"] == "not_selected"
    cards = by_key["initial_eval"]["applications"]
    assert [card["id"] for card in cards] == [str(first)]
    assert cards[0]["candidate_name"] == "Ann"
    assert cards[0]["version"] == 1
    assert cards[0]["days_in_stage"] == 0
    assert by_key["applied"]["applications"] == []


async def test_board_days_in_stage_floors_whole_days(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """days_in_stage is the floor of the days since the latest transition."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "initial_eval")
    await backdate_transitions(owner_engine, jobs_a.org_id, application_id, 3)
    client = await login_as("recruiter")
    body = (await client.get(f"/api/jobs/{jobs_a.deped_job_id}/board")).json()
    card = next(c for col in body["columns"] for c in col["applications"])
    assert card["days_in_stage"] == 3


async def test_evaluator_board_only_assigned_jobs(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """The evaluator sees the DepEd board (on its team) but gets 403 out_of_scope on tech."""
    await seed_application(owner_engine, jobs_a, "applied")
    client = await login_as("evaluator")
    allowed = await client.get(f"/api/jobs/{jobs_a.deped_job_id}/board")
    assert allowed.status_code == 200
    forbidden = await client.get(f"/api/jobs/{jobs_a.tech_job_id}/board")
    assert forbidden.status_code == 403
    assert error_code(forbidden) == "authz.out_of_scope"


async def test_board_unknown_and_other_org_job_is_404(
    login_as: LoginAs, jobs_a: SeededJobs, jobs_b: SeededJobs
) -> None:
    """Missing and RLS-hidden jobs answer the same 404."""
    client = await login_as("recruiter")
    assert (await client.get(f"/api/jobs/{uuid4()}/board")).status_code == 404
    other = await client.get(f"/api/jobs/{jobs_b.deped_job_id}/board")
    assert other.status_code == 404
    assert error_code(other) == "resource.not_found"


async def test_board_requires_application_view(login_as: LoginAs, jobs_a: SeededJobs) -> None:
    """Anonymous callers get 401."""
    client = await login_as("recruiter")
    client.cookies.clear()
    assert (await client.get(f"/api/jobs/{jobs_a.deped_job_id}/board")).status_code == 401


async def test_application_detail_lists_allowed_moves(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """Detail: history, current form, masked candidate and the hr_admin's allowed moves."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "initial_eval")
    admin = await login_as("hr_admin")
    response = await admin.get(f"/api/applications/{application_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(application_id)
    assert body["version"] == 1
    assert body["current_stage_key"] == "initial_eval"
    assert body["job"]["id"] == str(jobs_a.deped_job_id)
    assert body["candidate"]["email"] is not None
    assert body["current_stage_name"] == "Initial evaluation"
    assert [(h["from_stage"], h["to_stage"]) for h in body["history"]] == [(None, "applied")]
    # Names are resolved server-side; the initial entry has no from stage and a transition id.
    assert body["history"][0]["from_stage_name"] is None
    assert body["history"][0]["to_stage_name"] == "Applied"
    assert body["history"][0]["id"]
    assert body["history"][0]["actor"] is None
    moves = {move["to_stage"]: move for move in body["allowed_moves"]}
    assert set(moves) == {"assessment", "not_selected", "withdrawn"}
    assert moves["assessment"]["gate_ok"] is False
    assert moves["not_selected"]["requires_reason"] is True
    form = body["current_form"]
    assert form["key"] == "deped_qs_eval"
    assert "json_schema" in form
    assert "ui_schema" in form


async def test_application_detail_masks_candidate_and_hides_moves(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """Without candidate.view_sensitive email/phone are null; an evaluator has no moves."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "initial_eval")
    evaluator = await login_as("evaluator")
    body = (await evaluator.get(f"/api/applications/{application_id}")).json()
    assert body["candidate"]["email"] is None
    assert body["candidate"]["phone"] is None
    assert body["allowed_moves"] == []


async def test_application_detail_applied_has_no_form(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """The applied stage and terminals have no current form."""
    applied_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    client = await login_as("recruiter")
    body = (await client.get(f"/api/applications/{applied_id}")).json()
    assert body["current_form"] is None
    assert [move["to_stage"] for move in body["allowed_moves"]][0] == "initial_eval"


async def test_application_detail_scope_and_visibility(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    jobs_b: SeededJobs,
    owner_engine: AsyncEngine,
) -> None:
    """Out-of-scope is 403 out_of_scope; another org's application is 404."""
    tech_id, _ = await seed_application(owner_engine, jobs_a, "applied", tech=True)
    other_id, _ = await seed_application(owner_engine, jobs_b, "applied")
    evaluator = await login_as("evaluator")
    forbidden = await evaluator.get(f"/api/applications/{tech_id}")
    assert forbidden.status_code == 403
    assert error_code(forbidden) == "authz.out_of_scope"
    recruiter = await login_as("recruiter")
    hidden = await recruiter.get(f"/api/applications/{other_id}")
    assert hidden.status_code == 404


async def test_board_cards_narrow_by_application_scope(
    login_as: LoginAs, jobs_a: SeededJobs, org_users: OrgUsers, owner_engine: AsyncEngine
) -> None:
    """With application.view = own the board lists only the applications the caller created."""
    await set_grant_scope(owner_engine, jobs_a.org_id, "recruiter", "application.view", "own")
    recruiter_id = org_users[("a", "recruiter")].user_id
    mine, _ = await seed_application(owner_engine, jobs_a, "applied")
    await seed_application(owner_engine, jobs_a, "initial_eval")
    # `own` needs the job to be the recruiter's too; only one of the two applications is.
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(jobs_a.org_id)}
        )
        await connection.execute(
            text("UPDATE jobs SET created_by = :u WHERE id = :j"),
            {"u": recruiter_id, "j": jobs_a.deped_job_id},
        )
        await connection.execute(
            text("UPDATE applications SET created_by = :u WHERE id = :a"),
            {"u": recruiter_id, "a": mine},
        )
    board_url = f"/api/jobs/{jobs_a.deped_job_id}/board"
    body = (await (await login_as("recruiter")).get(board_url)).json()
    cards = [card for column in body["columns"] for card in column["applications"]]
    assert [card["id"] for card in cards] == [str(mine)]
    # An all-scope role still sees both.
    admin_body = (await (await login_as("hr_admin")).get(board_url)).json()
    assert sum(len(column["applications"]) for column in admin_body["columns"]) == 2


async def test_board_logs_and_skips_cards_with_unknown_stage(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A card on a stage the definition lacks is logged as an error and left out (no 500)."""
    good, _ = await seed_application(owner_engine, jobs_a, "initial_eval")
    bad, _ = await seed_application(owner_engine, jobs_a, "applied", tech=False)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(jobs_a.org_id)}
        )
        await connection.execute(
            text("UPDATE applications SET current_stage_key = 'ghost_stage' WHERE id = :a"),
            {"a": bad},
        )
    client = await login_as("recruiter")
    with capture_logs() as logs:
        response = await client.get(f"/api/jobs/{jobs_a.deped_job_id}/board")
    assert response.status_code == 200, response.text
    cards = [card["id"] for column in response.json()["columns"] for card in column["applications"]]
    assert cards == [str(good)]
    unknown = [entry for entry in logs if entry.get("code") == "board.unknown_stage"]
    assert len(unknown) == 1
    assert (unknown[0]["event"], unknown[0]["log_level"]) == ("app_error", "error")
    assert (unknown[0]["kind"], unknown[0]["retryable"]) == ("internal", False)
    assert unknown[0]["origin_function"] == "openflow.services.board.get_board"
    assert unknown[0]["stage_key"] == "ghost_stage"
    assert unknown[0]["application_id"] == str(bad)
