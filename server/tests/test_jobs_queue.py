"""Ops API for the background job queue: list, detail, retry of dead jobs."""

import asyncio
import json
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import LoginAs, OrgUsers, SeededJobs, SeededUser, seed_application

DEAD_ERROR = {
    "code": "email.rejected",
    "kind": "external",
    "retryable": False,
    "message": "The mail server rejected the message",
    "details": {"status": 550},
    "origin": {"module": "openflow.worker.handlers", "function": "send_email"},
}


async def seed_job(
    owner_engine: AsyncEngine,
    org_id: UUID,
    *,
    kind: str = "test_noop",
    status: str = "queued",
    last_error: dict[str, Any] | None = None,
    attempts: int = 0,
    max_attempts: int = 6,
    application_id: UUID | None = None,
) -> UUID:
    """Insert one job as the owner inside the org context and return its id."""
    # A dead or succeeded job has finished; a queued one has not.
    finished = "now()" if status in ("dead", "succeeded", "cancelled") else "NULL"
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_id)}
        )
        result = await connection.execute(
            text(
                "INSERT INTO background_jobs (org_id, kind, idempotency_key, status, attempts, "
                "max_attempts, last_error, application_id, finished_at) "
                "VALUES (:o, :k, gen_random_uuid()::text, :s, :a, :m, CAST(:e AS jsonb), :app, "
                f"{finished}) RETURNING id"
            ),
            {
                "o": org_id,
                "k": kind,
                "s": status,
                "a": attempts,
                "m": max_attempts,
                "e": json.dumps(last_error) if last_error else None,
                "app": application_id,
            },
        )
        return result.scalar_one()


async def seed_attempt(
    owner_engine: AsyncEngine, org_id: UUID, job_id: UUID, attempt: int, outcome: str
) -> None:
    """Insert one attempt row for the job."""
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_id)}
        )
        await connection.execute(
            text(
                "INSERT INTO background_job_attempts (org_id, job_id, attempt, started_at, "
                "outcome, error, worker_id) VALUES (:o, :j, :n, now(), :out, "
                "CAST(:e AS jsonb), 'w1')"
            ),
            {
                "o": org_id,
                "j": job_id,
                "n": attempt,
                "out": outcome,
                "e": json.dumps(DEAD_ERROR) if outcome == "failed" else None,
            },
        )


async def seed_dead_job(owner_engine: AsyncEngine, org_id: UUID, **kwargs: Any) -> UUID:
    """A dead job with a stored error."""
    return await seed_job(
        owner_engine, org_id, status="dead", last_error=DEAD_ERROR, attempts=6, **kwargs
    )


async def test_list_counts_and_filters(
    login_as: LoginAs, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Counts cover every status; each filter narrows; pages are disjoint and complete."""
    org = org_a.org_id
    expected: set[str] = set()
    expected.add(str(await seed_dead_job(owner_engine, org, kind="send_email")))
    expected.add(str(await seed_dead_job(owner_engine, org)))
    expected.add(str(await seed_job(owner_engine, org, status="succeeded")))
    expected.add(str(await seed_job(owner_engine, org, kind="send_email")))
    expected.add(str(await seed_job(owner_engine, org)))
    client = await login_as("owner")

    body = (await client.get("/api/jobs-queue")).json()
    assert body["counts"] == {"queued": 2, "running": 0, "succeeded": 1, "dead": 2, "cancelled": 0}
    assert {item["id"] for item in body["items"]} == expected
    assert body["next_before"] is None
    assert "payload" not in body["items"][0]

    # Status narrows the items but not the counts.
    dead = (await client.get("/api/jobs-queue", params={"status": "dead"})).json()
    assert {item["status"] for item in dead["items"]} == {"dead"}
    assert len(dead["items"]) == 2
    assert dead["counts"]["queued"] == 2
    # Kind narrows items and counts.
    email = (await client.get("/api/jobs-queue", params={"kind": "send_email"})).json()
    assert len(email["items"]) == 2
    assert email["counts"] == {"queued": 1, "running": 0, "succeeded": 0, "dead": 1, "cancelled": 0}
    # Error code.
    by_code = (await client.get("/api/jobs-queue", params={"code": "email.rejected"})).json()
    assert len(by_code["items"]) == 2
    assert (await client.get("/api/jobs-queue", params={"code": "nope"})).json()["items"] == []
    # Created range.
    future = (
        await client.get("/api/jobs-queue", params={"created_from": "2999-01-01T00:00:00Z"})
    ).json()
    assert future["items"] == []
    past = (
        await client.get("/api/jobs-queue", params={"created_to": "2999-01-01T00:00:00Z"})
    ).json()
    assert len(past["items"]) == 5
    # Unknown filter values are validation errors.
    assert (await client.get("/api/jobs-queue", params={"status": "bogus"})).status_code == 422
    assert (await client.get("/api/jobs-queue", params={"kind": "bogus"})).status_code == 422
    assert (await client.get("/api/jobs-queue", params={"limit": 0})).status_code == 422

    # Keyset paging: disjoint pages covering all rows, newest first.
    seen: list[str] = []
    before: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if before:
            params["before"] = before
        page = (await client.get("/api/jobs-queue", params=params)).json()
        seen.extend(item["id"] for item in page["items"])
        before = page["next_before"]
        if before is None:
            break
    assert len(seen) == len(set(seen)) == 5
    assert set(seen) == expected
    assert seen == sorted(seen, reverse=True)


async def test_detail_includes_attempts_and_last_error_fields(
    login_as: LoginAs, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Detail returns the job, its taxonomy error and attempts oldest first."""
    job_id = await seed_dead_job(owner_engine, org_a.org_id)
    await seed_attempt(owner_engine, org_a.org_id, job_id, 2, "failed")
    await seed_attempt(owner_engine, org_a.org_id, job_id, 1, "released")
    client = await login_as("owner")
    response = await client.get(f"/api/jobs-queue/{job_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["job"]["last_error"] == DEAD_ERROR
    assert body["job"]["status"] == "dead"
    assert [attempt["attempt"] for attempt in body["attempts"]] == [1, 2]
    assert body["attempts"][1]["error"] == DEAD_ERROR
    assert body["attempts"][0]["outcome"] == "released"
    assert body["attempts"][0]["worker_id"] == "w1"
    # Attempt numbers can repeat (release then retry), so rows are identified by their own id.
    ids = [attempt["id"] for attempt in body["attempts"]]
    assert all(ids) and len(set(ids)) == len(ids)


async def test_detail_keeps_attempts_with_the_same_number_distinct(
    login_as: LoginAs, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A released and a succeeded attempt can share a number; both come back with unique ids."""
    job_id = await seed_job(owner_engine, org_a.org_id, status="succeeded")
    await seed_attempt(owner_engine, org_a.org_id, job_id, 1, "released")
    await seed_attempt(owner_engine, org_a.org_id, job_id, 1, "succeeded")
    client = await login_as("owner")
    attempts = (await client.get(f"/api/jobs-queue/{job_id}")).json()["attempts"]
    assert [a["attempt"] for a in attempts] == [1, 1]
    assert attempts[0]["id"] != attempts[1]["id"]


async def test_job_carries_the_posting_id_of_its_application(
    login_as: LoginAs,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    jobs_a: SeededJobs,
) -> None:
    """job_id is the application's posting in list, detail and retry; None without application."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    linked = await seed_dead_job(owner_engine, org_a.org_id, application_id=application_id)
    unlinked = await seed_job(owner_engine, org_a.org_id)
    client = await login_as("owner")
    items = {i["id"]: i for i in (await client.get("/api/jobs-queue")).json()["items"]}
    assert items[str(linked)]["job_id"] == str(jobs_a.deped_job_id)
    assert items[str(unlinked)]["job_id"] is None
    detail = (await client.get(f"/api/jobs-queue/{linked}")).json()
    assert detail["job"]["job_id"] == str(jobs_a.deped_job_id)
    retried = (await client.post(f"/api/jobs-queue/{linked}/retry")).json()
    assert retried["job_id"] == str(jobs_a.deped_job_id)


async def test_retry_dead_job_requeues_and_audits(
    login_as: LoginAs, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Retry requeues now with three more attempts and writes an audit row."""
    job_id = await seed_dead_job(owner_engine, org_a.org_id, max_attempts=6)
    client = await login_as("owner")
    response = await client.post(f"/api/jobs-queue/{job_id}/retry")
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["status"], body["max_attempts"], body["finished_at"]) == ("queued", 9, None)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_a.org_id)}
        )
        row = (
            await connection.execute(
                text(
                    "SELECT status, max_attempts, run_at <= now() AS due, locked_by "
                    "FROM background_jobs WHERE id = :j"
                ),
                {"j": job_id},
            )
        ).one()
        audit = (
            await connection.execute(
                text(
                    "SELECT data FROM audit_log "
                    "WHERE entity_id = :j AND action = 'background_job.retry'"
                ),
                {"j": job_id},
            )
        ).all()
    assert (row.status, row.max_attempts, row.due, row.locked_by) == ("queued", 9, True, None)
    assert [entry.data for entry in audit] == [{"max_attempts": 9}]


async def test_retry_twice_second_is_conflict(
    login_as: LoginAs, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Two concurrent retries: exactly one wins, the other gets 409, max_attempts grows once."""
    job_id = await seed_dead_job(owner_engine, org_a.org_id, max_attempts=6)
    first = await login_as("owner")
    second = await login_as("owner")
    responses = await asyncio.gather(
        first.post(f"/api/jobs-queue/{job_id}/retry"),
        second.post(f"/api/jobs-queue/{job_id}/retry"),
    )
    assert sorted(response.status_code for response in responses) == [200, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert loser.json()["error"]["code"] == "background_job.not_dead"
    detail = (await first.get(f"/api/jobs-queue/{job_id}")).json()
    assert detail["job"]["max_attempts"] == 9


async def test_retry_non_dead_is_conflict(
    login_as: LoginAs, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Only dead jobs can be retried."""
    job_id = await seed_job(owner_engine, org_a.org_id, status="succeeded")
    client = await login_as("owner")
    response = await client.post(f"/api/jobs-queue/{job_id}/retry")
    assert (response.status_code, response.json()["error"]["code"]) == (
        409,
        "background_job.not_dead",
    )


async def test_other_org_job_is_404_for_detail_and_retry(
    login_as: LoginAs, owner_engine: AsyncEngine, org_b: SeededUser
) -> None:
    """Another org's job is invisible: both routes answer not_found."""
    job_id = await seed_dead_job(owner_engine, org_b.org_id)
    client = await login_as("owner", org="a")
    for response in (
        await client.get(f"/api/jobs-queue/{job_id}"),
        await client.post(f"/api/jobs-queue/{job_id}/retry"),
    ):
        assert (response.status_code, response.json()["error"]["code"]) == (
            404,
            "resource.not_found",
        )


async def test_org_a_list_never_shows_org_b_jobs(
    login_as: LoginAs, owner_engine: AsyncEngine, org_a: SeededUser, org_b: SeededUser
) -> None:
    """The list and counts only cover the caller's org."""
    mine = await seed_dead_job(owner_engine, org_a.org_id)
    await seed_dead_job(owner_engine, org_b.org_id)
    client = await login_as("owner", org="a")
    body = (await client.get("/api/jobs-queue")).json()
    assert [item["id"] for item in body["items"]] == [str(mine)]
    assert body["counts"]["dead"] == 1


async def test_recruiter_and_viewer_get_403(
    login_as: LoginAs, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Roles without jobs.view / jobs.retry are rejected on every route."""
    job_id = await seed_dead_job(owner_engine, org_a.org_id)
    for role in ("recruiter", "viewer"):
        client = await login_as(role)
        for response in (
            await client.get("/api/jobs-queue"),
            await client.get(f"/api/jobs-queue/{job_id}"),
            await client.post(f"/api/jobs-queue/{job_id}/retry"),
        ):
            assert response.status_code == 403


async def test_hr_admin_can_view_and_retry(
    login_as: LoginAs, owner_engine: AsyncEngine, org_a: SeededUser, org_users: OrgUsers
) -> None:
    """hr_admin holds both permissions."""
    job_id = await seed_dead_job(owner_engine, org_a.org_id)
    client = await login_as("hr_admin")
    assert (await client.get("/api/jobs-queue")).status_code == 200
    assert (await client.post(f"/api/jobs-queue/{job_id}/retry")).status_code == 200


async def test_created_bounds_are_inclusive_and_must_be_timezone_aware(
    login_as: LoginAs, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Naive bounds are 422; a job at the exact created_at is inside both inclusive bounds."""
    job_id = await seed_job(owner_engine, org_a.org_id)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_a.org_id)}
        )
        created_at = (
            await connection.execute(
                text("SELECT created_at FROM background_jobs WHERE id = :j"), {"j": job_id}
            )
        ).scalar_one()
    client = await login_as("owner")

    async def ids(**params: str) -> list[str]:
        """Job ids returned for the given bound parameters."""
        response = await client.get("/api/jobs-queue", params=params)
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()["items"]]

    assert (
        await client.get("/api/jobs-queue", params={"created_from": "2020-01-01T00:00:00"})
    ).status_code == 422
    assert (
        await client.get("/api/jobs-queue", params={"created_to": "2020-01-01T00:00:00"})
    ).status_code == 422
    assert await ids(created_from=created_at.isoformat()) == [str(job_id)]
    assert await ids(created_to=created_at.isoformat()) == [str(job_id)]
    earlier = (created_at - timedelta(microseconds=1)).isoformat()
    assert await ids(created_to=earlier) == []


async def test_partially_stored_last_error_does_not_break_list_or_detail(
    login_as: LoginAs, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A last_error holding only a code is listed and shown as stored."""
    job_id = await seed_job(owner_engine, org_a.org_id, status="dead", last_error={"code": "x.y"})
    client = await login_as("owner")
    listing = await client.get("/api/jobs-queue")
    assert listing.status_code == 200
    assert listing.json()["items"][0]["last_error"]["code"] == "x.y"
    detail = await client.get(f"/api/jobs-queue/{job_id}")
    assert detail.status_code == 200
    assert detail.json()["job"]["last_error"]["code"] == "x.y"
