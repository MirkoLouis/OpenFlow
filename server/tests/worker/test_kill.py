"""Kill-test: SIGKILL a worker mid-batch; a second worker loses nothing, succeeds each job once."""

import asyncio
import signal
import threading
from collections import Counter
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import SeededUser
from tests.worker.process_helpers import running_worker, wait_until
from tests.worker.test_runner import add_job, owner_sql

JOB_COUNT = 30


class Sink:
    """Records every Idempotency-Key received and applies each key at most once."""

    def __init__(self) -> None:
        """Start empty; the lock guards the collections shared with handler threads."""
        self.received: list[str] = []
        self.applied: set[str] = set()
        self.lock = threading.Lock()

    def record(self, key: str) -> None:
        """Note a delivery; a repeated key is deduplicated (applied is a set)."""
        with self.lock:
            self.received.append(key)
            self.applied.add(key)

    def distinct_received(self) -> int:
        """How many different keys arrived so far."""
        with self.lock:
            return len(set(self.received))


@pytest.fixture
def sink() -> Iterator[tuple[Sink, str]]:
    """Serve the sink on 127.0.0.1 (ephemeral port) in a daemon thread; shut it down after."""
    state = Sink()

    class Handler(BaseHTTPRequestHandler):
        """Answer every POST with 200 after recording its idempotency key."""

        def do_POST(self) -> None:  # noqa: N802 - http.server naming
            """Record the key, drain the body and reply 200."""
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            state.record(self.headers["Idempotency-Key"])
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            """Keep test output quiet."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield state, f"http://127.0.0.1:{server.server_address[1]}/sink"
    finally:
        server.shutdown()
        server.server_close()


async def test_kill_mid_batch_loses_nothing_and_succeeds_each_job_once(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,
    org_a: SeededUser,
    sink: tuple[Sink, str],
) -> None:
    """SIGKILL mid-batch, wait out the lease, finish with a second worker: exactly-once effect."""
    state, sink_url = sink
    keys = {f"kill-{index}" for index in range(JOB_COUNT)}
    # Enqueue the jobs, each sleeping 200 ms (+25 ms per index) before posting to the sink. The
    # stagger keeps batch members from finishing together: a batch always has a job still running
    # when the 6th delivery arrives (the 6th is the 2nd of a batch of 4), so the kill is mid-batch.
    for index in range(JOB_COUNT):
        await add_job(
            app_engine,
            owner_engine,
            org_a.org_id,
            payload={"sleep_ms": 200 + 25 * index},
            key=f"kill-{index}",
        )
    first_args = ("--concurrency", "4", "--lease-seconds", "2", "--poll-seconds", "0.2")
    with running_worker(*first_args, OPENFLOW_TEST_NOOP_SINK_URL=sink_url) as first:

        async def enough_progress() -> bool:
            """True once at least 6 distinct jobs reached the sink."""
            return state.distinct_received() >= 6

        assert await wait_until(enough_progress, 30.0, interval=0.01)
        first.send_signal(signal.SIGKILL)
        await asyncio.to_thread(first.wait, 10)

    statuses = await owner_sql(
        owner_engine, org_a.org_id, "SELECT status FROM background_jobs WHERE kind = 'test_noop'"
    )
    # A running job proves the kill landed mid-batch.
    assert any(row.status == "running" for row in statuses), Counter(row.status for row in statuses)

    # Let every orphaned lease expire, then finish the rest with a second worker.
    await asyncio.sleep(2.5)
    second_args = ("--once", "--concurrency", "4", "--lease-seconds", "2", "--poll-seconds", "0.2")
    with running_worker(*second_args, OPENFLOW_TEST_NOOP_SINK_URL=sink_url) as second:
        assert await asyncio.to_thread(second.wait, 60) == 0

    jobs = await owner_sql(
        owner_engine,
        org_a.org_id,
        "SELECT id, status FROM background_jobs WHERE kind = 'test_noop'",
    )
    assert len(jobs) == JOB_COUNT
    assert {job.status for job in jobs} == {"succeeded"}
    # The sink applied every idempotency key exactly once (as a set).
    assert state.applied == keys
    attempts = await owner_sql(
        owner_engine, org_a.org_id, "SELECT job_id, outcome FROM background_job_attempts"
    )
    succeeded_per_job = [attempt.job_id for attempt in attempts if attempt.outcome == "succeeded"]
    assert sorted(succeeded_per_job) == sorted(job.id for job in jobs)
    assert any(attempt.outcome == "lease_expired" for attempt in attempts)
    print(f"duplicate deliveries deduplicated by the sink: {len(state.received) - JOB_COUNT}")
