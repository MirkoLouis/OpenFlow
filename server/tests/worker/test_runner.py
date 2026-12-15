"""Worker core: claim, process, retry with backoff, dead letter, lease fencing."""

import asyncio
import json
import random
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from structlog.testing import capture_logs

from openflow.core import error_catalog
from openflow.core.db import session_factory_for, set_org_context
from openflow.core.errors import AppError
from openflow.repositories import background_jobs as background_jobs_repository
from openflow.repositories import job_claims
from openflow.worker.handlers import HANDLERS, JobContext
from openflow.worker.runner import Worker, WorkerConfig, error_record
from tests.conftest import SeededUser

DEFAULT_LEASE = timedelta(seconds=120)


async def owner_sql(owner_engine: AsyncEngine, org_id: UUID, sql: str, **params: Any) -> list[Any]:
    """Run a statement as the owner inside the org context and return any rows."""
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_id)}
        )
        result = await connection.execute(text(sql), params)
        return list(result.all()) if result.returns_rows else []


async def add_job(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,
    org_id: UUID,
    *,
    kind: str = "test_noop",
    payload: dict[str, Any] | None = None,
    key: str | None = None,
    max_attempts: int | None = None,
) -> UUID:
    """Insert one queued job through the app role (like the move does) and return its id."""
    async with session_factory_for(app_engine)() as session, session.begin():
        await set_org_context(session, org_id)
        job_id = await background_jobs_repository.insert_job(
            session,
            org_id=org_id,
            kind=kind,
            payload=payload or {},
            idempotency_key=key or f"key-{random.random()}",
            application_id=None,
            source_transition_id=None,
        )
    # max_attempts is not an insert parameter; set it as the owner when a test needs it.
    if max_attempts is not None:
        await owner_sql(
            owner_engine,
            org_id,
            "UPDATE background_jobs SET max_attempts = :m WHERE id = :j",
            m=max_attempts,
            j=job_id,
        )
    return job_id


async def job_row(owner_engine: AsyncEngine, org_id: UUID, job_id: UUID) -> Any:
    """The job's current row."""
    rows = await owner_sql(
        owner_engine, org_id, "SELECT * FROM background_jobs WHERE id = :j", j=job_id
    )
    return rows[0]


async def attempts_of(owner_engine: AsyncEngine, org_id: UUID, job_id: UUID) -> list[Any]:
    """The job's attempt rows in attempt order."""
    return await owner_sql(
        owner_engine,
        org_id,
        "SELECT * FROM background_job_attempts WHERE job_id = :j ORDER BY attempt, finished_at",
        j=job_id,
    )


async def expire_lease(owner_engine: AsyncEngine, org_id: UUID, job_id: UUID) -> None:
    """Make the job's lease already expired (as if its worker had crashed)."""
    await owner_sql(
        owner_engine,
        org_id,
        "UPDATE background_jobs SET locked_until = now() - interval '1 second' WHERE id = :j",
        j=job_id,
    )


def make_worker(
    app_engine: AsyncEngine,
    worker_id: str = "w1",
    *,
    handlers: Any = HANDLERS,
    lease: timedelta = DEFAULT_LEASE,
    concurrency: int = 4,
) -> Worker:
    """A worker on the app role with a seeded rng."""
    config = WorkerConfig(worker_id=worker_id, concurrency=concurrency, lease=lease)
    return Worker(session_factory_for(app_engine), config, handlers=handlers, rng=random.Random(7))


async def start_sink(
    received: list[tuple[dict[str, str], bytes]], status: int
) -> tuple[asyncio.Server, str]:
    """A tiny HTTP server on localhost that records requests and answers with `status`."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Read one request, record headers and body, answer, close."""
        head = (await reader.readuntil(b"\r\n\r\n")).decode().split("\r\n")
        headers = {
            line.split(":", 1)[0].lower(): line.split(":", 1)[1].strip()
            for line in head[1:]
            if ":" in line
        }
        body = await reader.readexactly(int(headers.get("content-length", "0")))
        received.append((headers, body))
        reply = f"HTTP/1.1 {status} X\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
        writer.write(reply.encode())
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, f"http://127.0.0.1:{port}/sink"


async def test_success_marks_succeeded_with_one_attempt_row(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A clean run ends succeeded, unlocked, with a single succeeded attempt."""
    job_id = await add_job(app_engine, owner_engine, org_a.org_id)
    assert await make_worker(app_engine).drain() == 1
    job = await job_row(owner_engine, org_a.org_id, job_id)
    assert (job.status, job.attempts, job.locked_by, job.last_error) == ("succeeded", 1, None, None)
    assert job.finished_at is not None
    attempts = await attempts_of(owner_engine, org_a.org_id, job_id)
    assert [(a.attempt, a.outcome, a.worker_id) for a in attempts] == [(1, "succeeded", "w1")]
    assert attempts[0].started_at is not None


async def test_handler_note_is_stored_on_the_succeeded_attempt(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A returned note is recorded on the attempt; the job itself carries no error."""

    async def finish_with_note(session: AsyncSession, ctx: JobContext) -> AppError:
        """Handler that succeeds but has something to say."""
        return AppError(error_catalog.RESOURCE_NOT_FOUND, "nothing to do")

    job_id = await add_job(app_engine, owner_engine, org_a.org_id)
    await make_worker(app_engine, handlers={"test_noop": finish_with_note}).drain()
    job = await job_row(owner_engine, org_a.org_id, job_id)
    assert (job.status, job.last_error) == ("succeeded", None)
    (attempt,) = await attempts_of(owner_engine, org_a.org_id, job_id)
    assert attempt.outcome == "succeeded"
    assert attempt.error["code"] == "resource.not_found"
    assert attempt.error["message"] == "nothing to do"


async def test_retryable_error_requeues_with_backoff(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A retryable AppError requeues the job with a jittered delay and the error JSON."""
    job_id = await add_job(
        app_engine,
        owner_engine,
        org_a.org_id,
        payload={"fail_code": "dependency.database_unavailable"},
    )
    await make_worker(app_engine).run_batch()
    job = await job_row(owner_engine, org_a.org_id, job_id)
    assert (job.status, job.attempts, job.locked_by) == ("queued", 1, None)
    delay = (
        await owner_sql(
            owner_engine,
            org_a.org_id,
            "SELECT run_at > now() + interval '20 seconds' AS later FROM background_jobs "
            "WHERE id = :j",
            j=job_id,
        )
    )[0]
    assert delay.later is True
    assert job.last_error["code"] == "dependency.database_unavailable"
    assert job.last_error["retryable"] is True
    assert set(job.last_error) == {"code", "kind", "retryable", "message", "details", "origin"}
    assert set(job.last_error["origin"]) == {"module", "function"}
    attempts = await attempts_of(owner_engine, org_a.org_id, job_id)
    assert [(a.attempt, a.outcome) for a in attempts] == [(1, "failed")]
    assert attempts[0].error["code"] == "dependency.database_unavailable"


async def test_non_retryable_error_goes_straight_to_dead(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A non-retryable AppError dead-letters on the first attempt."""
    job_id = await add_job(
        app_engine, owner_engine, org_a.org_id, payload={"fail_code": "move.gate_failed"}
    )
    await make_worker(app_engine).drain()
    job = await job_row(owner_engine, org_a.org_id, job_id)
    assert (job.status, job.attempts, job.locked_by) == ("dead", 1, None)
    assert job.finished_at is not None
    assert job.last_error["code"] == "move.gate_failed"
    assert len(await attempts_of(owner_engine, org_a.org_id, job_id)) == 1


async def test_retryable_error_dead_after_max_attempts(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A retryable error that keeps failing ends dead once attempts reach max_attempts."""
    job_id = await add_job(
        app_engine,
        owner_engine,
        org_a.org_id,
        payload={"fail_code": "dependency.database_unavailable"},
        max_attempts=2,
    )
    worker = make_worker(app_engine)
    await worker.run_batch()
    # Skip the backoff delay so the second batch picks the job up again.
    await owner_sql(
        owner_engine,
        org_a.org_id,
        "UPDATE background_jobs SET run_at = now() WHERE id = :j",
        j=job_id,
    )
    await worker.run_batch()
    job = await job_row(owner_engine, org_a.org_id, job_id)
    assert (job.status, job.attempts) == ("dead", 2)
    attempts = await attempts_of(owner_engine, org_a.org_id, job_id)
    assert [(a.attempt, a.outcome) for a in attempts] == [(1, "failed"), (2, "failed")]


async def test_unexpected_exception_is_internal_unexpected_with_origin(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A RuntimeError becomes internal.unexpected with the raising function as origin."""
    job_id = await add_job(
        app_engine, owner_engine, org_a.org_id, payload={"raise_unexpected": True}
    )
    await make_worker(app_engine).drain()
    job = await job_row(owner_engine, org_a.org_id, job_id)
    assert job.status == "dead"
    assert job.last_error["code"] == "internal.unexpected"
    assert job.last_error["origin"]["function"].endswith("test_noop.run")


async def test_unhandled_kind_is_never_claimed(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A kind without a handler stays queued untouched."""
    job_id = await add_job(app_engine, owner_engine, org_a.org_id, kind="send_email")
    assert await make_worker(app_engine).drain() == 0
    job = await job_row(owner_engine, org_a.org_id, job_id)
    assert (job.status, job.attempts) == ("queued", 0)


async def test_lease_lost_rolls_back(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """If another worker took the job meanwhile, nothing of this attempt is committed."""
    job_id = await add_job(app_engine, owner_engine, org_a.org_id)

    async def steal_lease(session: AsyncSession, ctx: JobContext) -> None:
        """Handler that lets the owner hand the job to another worker mid-run."""
        await owner_sql(
            owner_engine,
            ctx.org_id,
            "UPDATE background_jobs SET locked_by = 'other' WHERE id = :j",
            j=ctx.job_id,
        )

    worker = make_worker(app_engine, handlers={"test_noop": steal_lease})
    with capture_logs() as logs:
        await worker.run_batch()
    job = await job_row(owner_engine, org_a.org_id, job_id)
    assert (job.status, job.locked_by) == ("running", "other")
    attempts = await attempts_of(owner_engine, org_a.org_id, job_id)
    assert not [a for a in attempts if a.outcome == "succeeded"]
    assert any(log.get("code") == "background_job.lease_lost" for log in logs)


async def test_expired_lease_is_reclaimed_with_lease_expired_attempt(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A crashed worker's expired lease is taken over and the lost attempt is logged."""
    job_id = await add_job(app_engine, owner_engine, org_a.org_id)
    # Worker w1 claims the job and never finishes it.
    async with session_factory_for(app_engine)() as session, session.begin():
        claimed = await job_claims.claim_jobs(session, "w1", ["test_noop"], 1, DEFAULT_LEASE)
    assert [row.id for row in claimed] == [job_id]
    await expire_lease(owner_engine, org_a.org_id, job_id)
    assert await make_worker(app_engine, "w2").drain() == 1
    job = await job_row(owner_engine, org_a.org_id, job_id)
    assert (job.status, job.attempts) == ("succeeded", 2)
    attempts = await attempts_of(owner_engine, org_a.org_id, job_id)
    assert [(a.attempt, a.outcome) for a in attempts] == [(1, "lease_expired"), (2, "succeeded")]


async def test_expired_lease_at_max_attempts_goes_dead(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """An expired lease on the last attempt dead-letters the job instead of rerunning it."""
    job_id = await add_job(app_engine, owner_engine, org_a.org_id, max_attempts=1)
    async with session_factory_for(app_engine)() as session, session.begin():
        await job_claims.claim_jobs(session, "w1", ["test_noop"], 1, DEFAULT_LEASE)
    await expire_lease(owner_engine, org_a.org_id, job_id)
    assert await make_worker(app_engine, "w2").drain() == 0
    job = await job_row(owner_engine, org_a.org_id, job_id)
    assert (job.status, job.last_error["code"]) == ("dead", "background_job.lease_expired")
    attempts = await attempts_of(owner_engine, org_a.org_id, job_id)
    assert [(a.attempt, a.outcome) for a in attempts] == [(1, "lease_expired")]
    # The SQL-written error must equal the catalog spec's fields.
    spec = error_catalog.BACKGROUND_JOB_LEASE_EXPIRED
    assert job.last_error["code"] == spec.code
    assert job.last_error["kind"] == spec.kind == "internal"
    assert job.last_error["retryable"] is True
    assert job.last_error["retryable"] == bool(spec.retryable)
    assert job.last_error["message"] == spec.message


async def test_stale_attempt_by_same_worker_id_cannot_finish_newer_attempt(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """The same worker id reclaiming its expired job must not let the stale run finish it."""
    job_id = await add_job(app_engine, owner_engine, org_a.org_id)

    async def reclaim_meanwhile(session: AsyncSession, ctx: JobContext) -> None:
        """Simulate expiry plus a reclaim by the same worker id: attempt 2 is now running."""
        await owner_sql(
            owner_engine,
            ctx.org_id,
            "UPDATE background_jobs SET attempts = attempts + 1 WHERE id = :j",
            j=ctx.job_id,
        )

    worker = make_worker(app_engine, handlers={"test_noop": reclaim_meanwhile})
    await worker.run_batch()
    job = await job_row(owner_engine, org_a.org_id, job_id)
    assert (job.status, job.attempts, job.locked_by) == ("running", 2, "w1")
    attempts = await attempts_of(owner_engine, org_a.org_id, job_id)
    assert not attempts


async def test_one_failure_logging_error_does_not_abort_the_batch(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If logging one job's failure raises, the other jobs of the batch still finish."""
    failing = await add_job(
        app_engine, owner_engine, org_a.org_id, payload={"fail_code": "move.gate_failed"}
    )
    fine = [await add_job(app_engine, owner_engine, org_a.org_id) for _ in range(2)]
    worker = make_worker(app_engine)
    real_log_failure = worker.log_failure
    calls = {"count": 0}

    def broken_log_failure(error: Exception, **context: Any) -> None:
        """Raise on the first call (the failing job's record), then log normally."""
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("logger down")
        real_log_failure(error, **context)

    monkeypatch.setattr(worker, "log_failure", broken_log_failure)
    assert await worker.run_batch() == 3
    for job_id in fine:
        assert (await job_row(owner_engine, org_a.org_id, job_id)).status == "succeeded"
    # The failing job was rolled back and keeps its lease until it expires.
    assert (await job_row(owner_engine, org_a.org_id, failing)).status == "running"


async def test_worker_acts_only_under_job_org(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser, org_b: SeededUser
) -> None:
    """The handler's transaction is bound to the job's org: RLS shows only that org's rows."""
    seen: dict[UUID, tuple[str, int]] = {}
    # One job per org, so each org has exactly one visible row when the handler runs.
    for org in (org_a, org_b):
        await add_job(app_engine, owner_engine, org.org_id)

    async def spy(session: AsyncSession, ctx: JobContext) -> None:
        """Record the tenant setting and the visible job rows of this transaction."""
        org_setting = (
            await session.execute(text("SELECT current_setting('app.org_id')"))
        ).scalar_one()
        visible = (await session.execute(text("SELECT count(*) FROM background_jobs"))).scalar_one()
        seen[ctx.org_id] = (org_setting, visible)

    await make_worker(app_engine, handlers={"test_noop": spy}).drain()
    assert seen == {
        org_a.org_id: (str(org_a.org_id), 1),
        org_b.org_id: (str(org_b.org_id), 1),
    }


async def test_two_workers_never_run_same_job(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Two workers draining at once split 40 jobs: each job succeeds exactly once."""
    job_ids = [
        await add_job(app_engine, owner_engine, org_a.org_id, payload={"sleep_ms": 20})
        for _ in range(40)
    ]
    totals = await asyncio.gather(
        make_worker(app_engine, "w1").drain(), make_worker(app_engine, "w2").drain()
    )
    assert sum(totals) == 40
    rows = await owner_sql(
        owner_engine,
        org_a.org_id,
        "SELECT job_id, count(*) AS n FROM background_job_attempts "
        "WHERE outcome = 'succeeded' GROUP BY job_id",
    )
    assert {row.job_id: row.n for row in rows} == {job_id: 1 for job_id in job_ids}


async def test_concurrent_claims_are_disjoint(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Two simultaneous claim calls never return the same job."""
    for _ in range(20):
        await add_job(app_engine, owner_engine, org_a.org_id)
    factory = session_factory_for(app_engine)

    async def claim(worker_id: str) -> set[UUID]:
        """Claim up to 10 jobs in their own transaction."""
        async with factory() as session, session.begin():
            rows = await job_claims.claim_jobs(session, worker_id, ["test_noop"], 10, DEFAULT_LEASE)
            return {row.id for row in rows}

    first, second = await asyncio.gather(claim("w1"), claim("w2"))
    assert first
    assert second
    assert not first & second


async def test_worker_survives_claim_database_error(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A database error while claiming is logged as a dependency error, then claiming resumes."""
    job_id = await add_job(app_engine, owner_engine, org_a.org_id)
    real_claim = job_claims.claim_jobs
    calls = {"count": 0}

    async def flaky_claim(*args: Any, **kwargs: Any) -> Any:
        """Fail the first call like a dropped connection, then behave normally."""
        calls["count"] += 1
        if calls["count"] == 1:
            raise OperationalError("SELECT 1", {}, Exception("connection lost"))
        return await real_claim(*args, **kwargs)

    monkeypatch.setattr(job_claims, "claim_jobs", flaky_claim)
    worker = make_worker(app_engine)
    with capture_logs() as logs:
        assert await worker.run_batch() == 0
    assert any(log.get("code") == "dependency.database_unavailable" for log in logs)
    assert await worker.run_batch() == 1
    assert (await job_row(owner_engine, org_a.org_id, job_id)).status == "succeeded"


async def test_noop_posts_idempotency_key_to_configured_sink(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the sink URL in the environment, test_noop POSTs the job id and idempotency key."""
    received: list[tuple[dict[str, str], bytes]] = []
    server, url = await start_sink(received, status=200)
    monkeypatch.setenv("OPENFLOW_TEST_NOOP_SINK_URL", url)
    try:
        job_id = await add_job(app_engine, owner_engine, org_a.org_id, key="the-key")
        await make_worker(app_engine).drain()
    finally:
        server.close()
    headers, body = received[0]
    assert headers["idempotency-key"] == "the-key"
    assert json.loads(body) == {"job_id": str(job_id)}


async def test_noop_sink_failure_is_retryable_dependency_error(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-2xx sink answer requeues the job as dependency.test_sink_failed."""
    server, url = await start_sink([], status=500)
    monkeypatch.setenv("OPENFLOW_TEST_NOOP_SINK_URL", url)
    try:
        job_id = await add_job(app_engine, owner_engine, org_a.org_id)
        await make_worker(app_engine).run_batch()
    finally:
        server.close()
    job = await job_row(owner_engine, org_a.org_id, job_id)
    assert job.status == "queued"
    assert job.last_error["code"] == "dependency.test_sink_failed"


async def test_lease_is_renewed_while_a_job_runs(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A job outliving its lease keeps it through renewal and is not taken over."""
    job_id = await add_job(app_engine, owner_engine, org_a.org_id, payload={"sleep_ms": 2500})
    worker = make_worker(app_engine, lease=timedelta(seconds=1.5))
    rival = make_worker(app_engine, "rival", lease=timedelta(seconds=1.5))

    async def rival_polls() -> int:
        """A second worker polling after the original lease would have run out."""
        await asyncio.sleep(1.8)
        claimed = 0
        # Poll a few times across the rest of the run; a renewed lease must never be claimable.
        for _ in range(3):
            claimed += await rival.run_batch()
            await asyncio.sleep(0.2)
        return claimed

    mine, stolen = await asyncio.gather(worker.run_batch(), rival_polls())
    assert (mine, stolen) == (1, 0)
    job = await job_row(owner_engine, org_a.org_id, job_id)
    attempts = await attempts_of(owner_engine, org_a.org_id, job_id)
    assert (job.status, job.attempts) == ("succeeded", 1)
    assert [a.outcome for a in attempts] == ["succeeded"]


def test_error_record_survives_unserialisable_details() -> None:
    """Details json cannot encode (sets, objects) are stringified instead of raising."""

    class Opaque:
        """An object with no JSON form."""

        def __repr__(self) -> str:
            return "<opaque>"

    err = AppError(error_catalog.BACKGROUND_JOB_LEASE_LOST, details={"ids": {1}, "obj": Opaque()})
    record = error_record(err)
    assert record["code"] == error_catalog.BACKGROUND_JOB_LEASE_LOST.code
    assert record["details"]["ids"] == "{1}"
    assert record["details"]["obj"] == "<opaque>"
    # The stored form must be encodable.
    json.dumps(record)


async def test_renewal_logs_unexpected_errors_and_keeps_renewing(
    app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-database failure in a renewal is logged, and the next tick still renews."""
    worker = make_worker(app_engine, lease=timedelta(seconds=0.3))
    calls = {"count": 0}

    async def flaky_renew() -> None:
        """Fail on the first tick with an unexpected error, succeed afterwards."""
        calls["count"] += 1
        if calls["count"] == 1:
            raise ValueError("boom")

    monkeypatch.setattr(worker, "renew_leases", flaky_renew)
    with capture_logs() as logs:
        task = asyncio.create_task(worker.renew_until_cancelled())
        await asyncio.sleep(0.5)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    # The task outlived the failure: more than one tick ran, and the failure was logged.
    assert calls["count"] >= 2
    assert any(entry.get("code") == "internal.unexpected" for entry in logs)
