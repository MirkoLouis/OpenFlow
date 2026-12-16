"""The sample data and server answers the guided demo tour relies on.

The other side of this contract is web/src/features/tour/steps.ts: every sample name, stage,
account and server answer its copy and checks name is pinned here, so a change to the sample data
fails in this file and not in front of a visitor.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine
from typer.testing import CliRunner

from openflow.cli import app
from openflow.core.config import Settings
from openflow.main import create_app
from openflow.services.demo_data import DEPED_QUALIFIED
from openflow.worker.handlers import build_handlers
from tests.actions.test_generate_document import real_converter
from tests.actions.test_notify_role import make_worker
from tests.conftest import TEST_ORIGIN

DEMO_PASSWORD = "openflow-demo"
DEPED_JOB_TITLE = "DepEd Teacher I"
# Stage key -> the display name the tour copy puts in quotes.
STAGE_NAMES = {
    "initial_eval": "Initial evaluation",
    "assessment": "Assessment",
    "appointment": "Appointment",
}
# (login, org) for every account the tour signs in as.
TOUR_ACCOUNTS = (
    ("recruiter", "demo-a"),
    ("hr_admin", "demo-a"),
    ("evaluator", "demo-a"),
    ("hiring_manager", "demo-a"),
    ("evaluator2", "demo-a"),
    ("recruiter", "demo-b"),
)

SignIn = Callable[[str, str], Awaitable[httpx.AsyncClient]]


@dataclass(frozen=True)
class SampleIds:
    """Ids of the sample records the tour names."""

    job_id: str
    maria_id: str
    luis_id: str
    jose_id: str


@dataclass(frozen=True)
class Tour:
    """A seeded demo plus a way to sign in as its sample users."""

    sign_in: SignIn
    storage: Path
    app_engine: AsyncEngine


def error_code(response: httpx.Response) -> str:
    """The error envelope's code."""
    return response.json()["error"]["code"]


@pytest_asyncio.fixture
async def tour(
    cli_database_env: None,
    test_settings: Settings,
    app_engine: AsyncEngine,
    tmp_path: Path,
) -> AsyncIterator[Tour]:
    """Run seed-demo (the truncating autouse fixture removes its rows) and serve the API."""
    result = await asyncio.to_thread(
        CliRunner().invoke, app, ["seed-demo", "--password", DEMO_PASSWORD]
    )
    assert result.exit_code == 0, result.output
    # The API reads PDFs from the directory the worker writes them to.
    api = create_app(test_settings.model_copy(update={"file_storage_dir": tmp_path}))
    transport = httpx.ASGITransport(app=api)
    opened: list[httpx.AsyncClient] = []

    async def sign_in(login: str, org: str) -> httpx.AsyncClient:
        """A same-origin client with its own cookies, logged in as `<login>@<org>.test`."""
        client = httpx.AsyncClient(
            transport=transport,
            base_url=TEST_ORIGIN,
            headers={"Origin": TEST_ORIGIN},
        )
        opened.append(client)
        response = await client.post(
            "/api/auth/login", json={"username": f"{login}@{org}.test", "password": DEMO_PASSWORD}
        )
        assert response.status_code == 200, f"{login}@{org}: {response.text}"
        return client

    yield Tour(sign_in, tmp_path, app_engine)
    for client in opened:
        await client.aclose()
    await api.state.engine.dispose()


async def get_json(client: httpx.AsyncClient, path: str) -> Any:
    """GET a path and return its JSON body, requiring 200."""
    response = await client.get(path)
    assert response.status_code == 200, f"{path}: {response.text}"
    return response.json()


async def read_board(recruiter: httpx.AsyncClient) -> Any:
    """The board of the DepEd job as the recruiter sees it, with the job id added."""
    jobs = await get_json(recruiter, "/api/jobs")
    (job,) = [item for item in jobs if item["title"] == DEPED_JOB_TITLE]
    board = await get_json(recruiter, f"/api/jobs/{job['id']}/board")
    return {**board, "job_id": job["id"]}


def board_cards(board: Any) -> dict[str, tuple[str, str]]:
    """Candidate name -> (application id, stage key) for every card of the board."""
    return {
        card["candidate_name"]: (card["id"], column["stage_key"])
        for column in board["columns"]
        for card in column["applications"]
    }


async def find_samples(recruiter: httpx.AsyncClient) -> SampleIds:
    """The DepEd job and the three applicants the tour names."""
    board = await read_board(recruiter)
    cards = board_cards(board)
    return SampleIds(
        board["job_id"], cards["Maria Santos"][0], cards["Luis Garcia"][0], cards["Jose Reyes"][0]
    )


async def detail_of(client: httpx.AsyncClient, application_id: str) -> Any:
    """The application detail (version, stage, history, allowed moves)."""
    return await get_json(client, f"/api/applications/{application_id}")


async def move(
    client: httpx.AsyncClient, application_id: str, to_stage: str, **extra: Any
) -> httpx.Response:
    """Move at the application's current version, the way the move buttons do."""
    version = (await detail_of(client, application_id))["version"]
    return await client.post(
        f"/api/applications/{application_id}/moves",
        json={"to_stage": to_stage, "expected_version": version, **extra},
    )


async def test_sample_data_matches_the_tour(tour: Tour) -> None:
    """The job, applicants, stage names and accounts the tour copy names all exist."""
    # Contract with web/src/features/tour/steps.ts: names, stage keys and display names, accounts.
    for login, org in TOUR_ACCOUNTS:
        await tour.sign_in(login, org)
    recruiter = await tour.sign_in("recruiter", "demo-a")
    board = await read_board(recruiter)
    cards = board_cards(board)
    assert cards["Maria Santos"][1] == "applied"
    assert cards["Luis Garcia"][1] == "ranking"
    names = {column["stage_key"]: column["name"] for column in board["columns"]}
    assert {key: names[key] for key in STAGE_NAMES} == STAGE_NAMES
    # The move buttons the copy quotes carry the same names.
    allowed = (await detail_of(recruiter, cards["Maria Santos"][0]))["allowed_moves"]
    assert {item["to_stage"]: item["name"] for item in allowed}["initial_eval"] == (
        STAGE_NAMES["initial_eval"]
    )


async def test_roles_the_tour_copy_states(tour: Tour) -> None:
    """An evaluator cannot move Maria; the HR admin may override a gate with a reason."""
    ids = await find_samples(await tour.sign_in("recruiter", "demo-a"))
    evaluator = await tour.sign_in("evaluator", "demo-a")
    refused = await move(evaluator, ids.maria_id, "initial_eval")
    assert refused.status_code == 403, refused.text
    # Jose rests in Initial evaluation without a saved evaluation, so his gate is closed.
    hr_admin = await tour.sign_in("hr_admin", "demo-a")
    closed = await move(hr_admin, ids.jose_id, "assessment")
    assert closed.status_code == 422, closed.text
    assert error_code(closed) == "move.gate_failed"
    overridden = await move(
        hr_admin, ids.jose_id, "assessment", override_gate=True, reason="Tour check"
    )
    assert overridden.status_code == 200, overridden.text
    assert overridden.json()["gate_overridden"] is True


async def test_whole_tour_through_the_api(tour: Tour) -> None:
    """Every step of the tour, as its account, with the requests the web app sends."""
    handlers = build_handlers(None, real_converter(tour.storage), tour.storage)
    worker = make_worker(tour.app_engine, handlers)
    await worker.drain()

    # Steps 1 and 2: the recruiter reads the board and moves Maria out of Applied.
    recruiter = await tour.sign_in("recruiter", "demo-a")
    ids = await find_samples(recruiter)
    moved = await move(recruiter, ids.maria_id, "initial_eval")
    assert moved.status_code == 200, moved.text
    assert (await detail_of(recruiter, ids.maria_id))["current_stage_key"] == "initial_eval"

    # Step 3: the move queued an email for Maria (nothing is sent in tests).
    hr_admin = await tour.sign_in("hr_admin", "demo-a")
    queued = await get_json(
        hr_admin, f"/api/jobs-queue?kind=send_email&application_id={ids.maria_id}"
    )
    assert len(queued["items"]) >= 1

    # Step 4: the gate refuses the HR admin while no evaluation is saved.
    refused = await move(hr_admin, ids.maria_id, "assessment")
    assert refused.status_code == 422, refused.text
    assert error_code(refused) == "move.gate_failed"

    # Steps 5 and 6: the evaluator's form is stored, then the same move succeeds.
    evaluator = await tour.sign_in("evaluator", "demo-a")
    saved = await evaluator.post(
        f"/api/applications/{ids.maria_id}/submissions",
        json={"stage_key": "initial_eval", "data": DEPED_QUALIFIED},
    )
    assert saved.status_code == 201, saved.text
    stored = await get_json(evaluator, f"/api/applications/{ids.maria_id}/submissions")
    assert [item["stage_key"] for item in stored] == ["initial_eval"]
    passed = await move(hr_admin, ids.maria_id, "assessment")
    assert passed.status_code == 200, passed.text
    maria = await detail_of(hr_admin, ids.maria_id)
    assert maria["current_stage_key"] == "assessment"
    last = maria["history"][-1]
    assert (last["to_stage"], last["gate_overridden"]) == ("assessment", False)

    # Step 7: Luis moves to Appointment, the worker makes his document, and it previews as a PDF.
    manager = await tour.sign_in("hiring_manager", "demo-a")
    appointed = await move(manager, ids.luis_id, "appointment")
    assert appointed.status_code == 200, appointed.text
    await worker.drain()
    documents = await get_json(manager, f"/api/applications/{ids.luis_id}/documents")
    assert len(documents) == 1
    preview_url = documents[0]["preview_url"]
    assert preview_url == f"/api/documents/{documents[0]['id']}/download"
    preview = await manager.get(preview_url)
    assert preview.status_code == 200
    assert preview.headers["content-type"] == "application/pdf"
    assert preview.content.startswith(b"%PDF-")

    # Step 8: Yuki's notification reaches the evaluator and can be marked read.
    notifications = await get_json(evaluator, "/api/notifications")
    (yuki,) = [item for item in notifications["items"] if item["title"].startswith("Yuki Tanaka")]
    assert yuki["read_at"] is None
    read = await evaluator.post(f"/api/notifications/{yuki['id']}/read")
    assert read.status_code == 204
    after = await get_json(evaluator, "/api/notifications")
    (yuki_after,) = [item for item in after["items"] if item["id"] == yuki["id"]]
    assert yuki_after["read_at"] is not None

    # Step 9: the HR admin opens a job that has at least one attempt.
    finished = await get_json(hr_admin, "/api/jobs-queue?status=succeeded")
    attempted = [item for item in finished["items"] if item["attempts"] >= 1]
    assert attempted
    entry = await get_json(hr_admin, f"/api/jobs-queue/{attempted[0]['id']}")
    assert len(entry["attempts"]) >= 1

    # Step 10: the second evaluator is on no team, so there are no jobs and no notifications.
    evaluator2 = await tour.sign_in("evaluator2", "demo-a")
    assert await get_json(evaluator2, "/api/jobs") == []
    assert (await get_json(evaluator2, "/api/notifications"))["items"] == []

    # Step 11: the other organization gets 404 for Maria's application.
    other_recruiter = await tour.sign_in("recruiter", "demo-b")
    hidden = await other_recruiter.get(f"/api/applications/{ids.maria_id}")
    assert hidden.status_code == 404, hidden.text


async def test_stage_keys_and_buttons_the_tour_relies_on(tour: Tour) -> None:
    """STAGES_LEFT are real moves from Appointment; the quoted move buttons carry their names."""
    # Contract with STAGES_LEFT and the quoted button names in web/src/features/tour/steps.ts.
    recruiter = await tour.sign_in("recruiter", "demo-a")
    ids = await find_samples(recruiter)
    hr_admin = await tour.sign_in("hr_admin", "demo-a")
    manager = await tour.sign_in("hiring_manager", "demo-a")

    # Step 7 button: the hiring manager sees "Appointment" on Luis (in Ranking).
    luis_moves = {
        item["to_stage"]: item["name"]
        for item in (await detail_of(manager, ids.luis_id))["allowed_moves"]
    }
    assert luis_moves["appointment"] == STAGE_NAMES["appointment"]

    # Steps 4 and 6 button: once Maria is in Initial evaluation, the HR admin sees "Assessment".
    moved = await move(recruiter, ids.maria_id, "initial_eval")
    assert moved.status_code == 200, moved.text
    maria_moves = {
        item["to_stage"]: item["name"]
        for item in (await detail_of(hr_admin, ids.maria_id))["allowed_moves"]
    }
    assert maria_moves["assessment"] == STAGE_NAMES["assessment"]

    # Step 7 check: with Luis in Appointment, the stages that mean "left it" are real targets.
    appointed = await move(manager, ids.luis_id, "appointment")
    assert appointed.status_code == 200, appointed.text
    from_appointment = {
        item["to_stage"] for item in (await detail_of(hr_admin, ids.luis_id))["allowed_moves"]
    }
    assert {"not_selected", "withdrawn"} <= from_appointment
