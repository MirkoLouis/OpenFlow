"""The worker loop: LISTEN/NOTIFY wake-up, poll fallback, health file and graceful shutdown."""

import asyncio
import signal
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.db import session_factory_for, set_org_context
from openflow.repositories import background_jobs as background_jobs_repository
from openflow.worker.loop import run_forever
from openflow.worker.runner import Worker, WorkerConfig
from tests.conftest import SeededUser, require_test_database, required_env
from tests.worker.process_helpers import running_worker, wait_until
from tests.worker.test_runner import add_job, attempts_of, job_row


def loop_worker(app_engine: AsyncEngine, poll_seconds: float) -> Worker:
    """A worker on the app role with the given poll interval."""
    config = WorkerConfig(
        worker_id="loop-worker",
        lease=timedelta(seconds=30),
        poll_seconds=poll_seconds,
        concurrency=4,
    )
    return Worker(session_factory_for(app_engine), config)


def listen_url() -> str:
    """The guarded test database URL in psycopg form."""
    url = require_test_database(required_env("TEST_DATABASE_URL"))
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


async def stop_loop(task: asyncio.Task[None], stop: asyncio.Event) -> None:
    """Ask the loop to stop and wait (bounded) for it to return."""
    stop.set()
    await asyncio.wait_for(task, timeout=10)


async def status_of(owner_engine: AsyncEngine, org_id: UUID, job_id: UUID) -> str:
    """The job's current status."""
    return (await job_row(owner_engine, org_id, job_id)).status


async def test_notify_wakes_worker_quickly(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """With a 30 s poll, a NOTIFY alone starts the job within 3 s."""
    stop = asyncio.Event()
    task = asyncio.create_task(run_forever(loop_worker(app_engine, 30), listen_url(), stop, None))
    try:
        # Let the loop reach its wait (LISTEN established, first drain done).
        await asyncio.sleep(1.0)
        async with session_factory_for(app_engine)() as session, session.begin():
            await set_org_context(session, org_a.org_id)
            job_id = await background_jobs_repository.insert_job(
                session,
                org_id=org_a.org_id,
                kind="test_noop",
                payload={},
                idempotency_key="notify-key",
                application_id=None,
                source_transition_id=None,
            )
            await background_jobs_repository.notify_new_jobs(session)

        async def succeeded() -> bool:
            """True once the job has run."""
            return await status_of(owner_engine, org_a.org_id, job_id) == "succeeded"

        assert await wait_until(succeeded, 3.0)
    finally:
        await stop_loop(task, stop)


async def test_poll_fallback_runs_due_job_without_notify(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """A job inserted with no NOTIFY is still found by the poll within 3 s."""
    stop = asyncio.Event()
    task = asyncio.create_task(run_forever(loop_worker(app_engine, 0.5), listen_url(), stop, None))
    try:
        await asyncio.sleep(0.7)
        # add_job inserts through the app role without calling notify_new_jobs.
        job_id = await add_job(app_engine, owner_engine, org_a.org_id)

        async def succeeded() -> bool:
            """True once the job has run."""
            return await status_of(owner_engine, org_a.org_id, job_id) == "succeeded"

        assert await wait_until(succeeded, 3.0)
    finally:
        await stop_loop(task, stop)


async def test_loop_survives_listener_connection_loss(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Terminating the LISTEN backend does not stop the loop: a new job still succeeds."""
    stop = asyncio.Event()
    task = asyncio.create_task(run_forever(loop_worker(app_engine, 0.3), listen_url(), stop, None))
    try:
        await asyncio.sleep(1.0)
        # The listener runs as the app role, which may terminate (and see) its own backends.
        async with app_engine.begin() as connection:
            result = await connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                    " WHERE query LIKE 'LISTEN%' AND datname = current_database()"
                    " AND pid <> pg_backend_pid()"
                )
            )
            terminated = result.all()
        # The listener's backend existed and was terminated.
        assert len(terminated) >= 1
        await asyncio.sleep(0.5)
        job_id = await add_job(app_engine, owner_engine, org_a.org_id)

        async def succeeded() -> bool:
            """True once the job has run despite the broken listener."""
            return await status_of(owner_engine, org_a.org_id, job_id) == "succeeded"

        assert await wait_until(succeeded, 5.0)
        # The loop is still running (it did not crash).
        assert not task.done()
    finally:
        await stop_loop(task, stop)


async def test_stopping_between_batches_claims_no_more(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """With stopping set mid-batch, the batch finishes and no further batch is claimed."""
    job_ids = [
        await add_job(app_engine, owner_engine, org_a.org_id, payload={"sleep_ms": 400})
        for _ in range(3)
    ]
    config = WorkerConfig(worker_id="stop-worker", concurrency=1, lease=timedelta(seconds=30))
    worker = Worker(session_factory_for(app_engine), config)
    draining = asyncio.create_task(worker.drain())

    async def one_running() -> bool:
        """True once the first batch holds a job."""
        return bool(worker.in_flight)

    assert await wait_until(one_running, 5.0)
    worker.stopping = True
    assert await asyncio.wait_for(draining, timeout=10) == 1
    statuses = sorted([await status_of(owner_engine, org_a.org_id, job_id) for job_id in job_ids])
    assert statuses == ["queued", "queued", "succeeded"]


async def test_once_drains_and_exits(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """--once semantics: drain every due job, then return without waiting."""
    job_ids = [await add_job(app_engine, owner_engine, org_a.org_id) for _ in range(6)]
    worker = loop_worker(app_engine, 30)
    await asyncio.wait_for(
        run_forever(worker, listen_url(), asyncio.Event(), None, once=True), timeout=15
    )
    # Every job ran (more than one batch of 4).
    for job_id in job_ids:
        assert await status_of(owner_engine, org_a.org_id, job_id) == "succeeded"


async def test_health_file_refreshed_by_heartbeat(app_engine: AsyncEngine, tmp_path: Path) -> None:
    """The health file exists at start and its mtime keeps advancing."""
    health = tmp_path / "health"
    stop = asyncio.Event()
    task = asyncio.create_task(
        run_forever(loop_worker(app_engine, 0.2), listen_url(), stop, health, heartbeat_seconds=0.2)
    )
    try:

        async def exists() -> bool:
            """True once the heartbeat created the file."""
            return health.exists()

        assert await wait_until(exists, 3.0)
        first = health.stat().st_mtime_ns

        async def advanced() -> bool:
            """True once a later heartbeat touched it again."""
            return health.stat().st_mtime_ns > first

        assert await wait_until(advanced, 3.0)
    finally:
        await stop_loop(task, stop)


async def test_health_file_stays_fresh_during_a_long_job(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser, tmp_path: Path
) -> None:
    """One 2.5 s job is running: the heartbeat still advances the mtime at least twice."""
    health = tmp_path / "health"
    job_id = await add_job(app_engine, owner_engine, org_a.org_id, payload={"sleep_ms": 2500})
    stop = asyncio.Event()
    task = asyncio.create_task(
        run_forever(loop_worker(app_engine, 30), listen_url(), stop, health, heartbeat_seconds=0.3)
    )
    try:

        async def running() -> bool:
            """True once the worker claimed the job."""
            return await status_of(owner_engine, org_a.org_id, job_id) == "running"

        assert await wait_until(running, 3.0)
        seen = {health.stat().st_mtime_ns}
        # Sample while the single job is still running; it needs about 2.5 s to finish.
        while await status_of(owner_engine, org_a.org_id, job_id) == "running":
            seen.add(health.stat().st_mtime_ns)
            await asyncio.sleep(0.1)
        # The initial value plus at least two advances happened during the job.
        assert len(seen) >= 3, seen
    finally:
        await stop_loop(task, stop)


async def test_sigterm_finishes_in_flight_job(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """SIGTERM mid-job: the job completes, the process exits 0, one attempt row."""
    job_id = await add_job(app_engine, owner_engine, org_a.org_id, payload={"sleep_ms": 1500})
    with running_worker("--poll-seconds", "0.2") as process:

        async def claimed() -> bool:
            """True once the worker holds the job."""
            return await status_of(owner_engine, org_a.org_id, job_id) == "running"

        assert await wait_until(claimed, 15.0)
        process.send_signal(signal.SIGTERM)
        exit_code = await asyncio.to_thread(process.wait, 20)
    assert exit_code == 0
    row = await job_row(owner_engine, org_a.org_id, job_id)
    assert row.status == "succeeded"
    assert len(await attempts_of(owner_engine, org_a.org_id, job_id)) == 1


async def test_shutdown_grace_releases_job(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Past the grace period the job is cancelled and released: queued, attempts 0, released row."""
    job_id = await add_job(app_engine, owner_engine, org_a.org_id, payload={"sleep_ms": 10000})
    args = ("--poll-seconds", "0.2", "--shutdown-grace-seconds", "0.5")
    with running_worker(*args) as process:

        async def claimed() -> bool:
            """True once the worker holds the job."""
            return await status_of(owner_engine, org_a.org_id, job_id) == "running"

        assert await wait_until(claimed, 15.0)
        process.send_signal(signal.SIGTERM)
        exit_code = await asyncio.to_thread(process.wait, 20)
    assert exit_code == 0
    row = await job_row(owner_engine, org_a.org_id, job_id)
    assert (row.status, row.attempts) == ("queued", 0)
    attempts = await attempts_of(owner_engine, org_a.org_id, job_id)
    assert "released" in [attempt.outcome for attempt in attempts]
