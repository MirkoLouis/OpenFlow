"""Kill-test: SIGKILL a worker mid-batch of emails; a second worker loses none through flaky."""

import asyncio
import signal
from collections import Counter

from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.email.message import message_id_for
from tests.conftest import LoginAs, SeededJobs, seed_application
from tests.email.mailpit import MailpitServer
from tests.test_outbox import post_move
from tests.worker.process_helpers import running_worker, wait_until
from tests.worker.test_runner import owner_sql

EMAIL_COUNT = 20
# Bound on the retry rounds of the second worker (each round retries what the flaky backend failed).
DRAIN_DEADLINE_SECONDS = 90.0
KILL_DEADLINE_SECONDS = 60.0


def email_environment(mailpit: MailpitServer) -> dict[str, str]:
    """Worker env: the flaky backend (seeded, 30 % faults) in front of the real Mailpit."""
    return {
        "EMAIL_BACKEND": "flaky",
        "EMAIL_FLAKY_RATE": "0.3",
        # Applies to worker 1; each later drain round uses 7 + round (see drain_round).
        "EMAIL_FLAKY_SEED": "7",
        "SMTP_HOST": "127.0.0.1",
        "SMTP_PORT": str(mailpit.smtp_port),
        "SMTP_TLS": "none",
        "SMTP_FROM": "hr@demo-a.test",
    }


async def test_kill_mid_batch_sends_each_email_once_through_flaky(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    mailpit: MailpitServer,
) -> None:
    """SIGKILL mid-batch; a second worker finishes: one store row and a Mailpit copy per email."""
    client = await login_as("hr_admin")
    # Each move to initial_eval enqueues one send_email job in its own transaction.
    for index in range(EMAIL_COUNT):
        # Candidate emails are unique per org, so each application gets its own address.
        application_id, _ = await seed_application(
            owner_engine, jobs_a, "applied", email=f"kill-{index}@c.test"
        )
        response = await post_move(client, application_id, "initial_eval")
        assert response.status_code == 200, response.text
    org_id = jobs_a.org_id
    job_sql = "SELECT idempotency_key, status FROM background_jobs WHERE kind = 'send_email'"
    keys = {row.idempotency_key for row in await owner_sql(owner_engine, org_id, job_sql)}
    assert len(keys) == EMAIL_COUNT

    env = email_environment(mailpit)
    first_args = ("--concurrency", "4", "--lease-seconds", "2", "--poll-seconds", "0.2")
    with running_worker(*first_args, **env) as first:

        async def mid_batch() -> bool:
            """True once >= 5 emails reached the store while some job is still running."""
            stored = await owner_sql(
                owner_engine, org_id, "SELECT count(*) AS n FROM email_mock_deliveries"
            )
            if stored[0].n < 5:
                return False
            rows = await owner_sql(owner_engine, org_id, job_sql)
            return any(row.status == "running" for row in rows)

        assert await wait_until(mid_batch, KILL_DEADLINE_SECONDS, interval=0.005)
        first.send_signal(signal.SIGKILL)
        await asyncio.to_thread(first.wait, 10)

    # The kill must have interrupted real work: a run where everything finished fails loudly.
    after_kill = await owner_sql(owner_engine, org_id, job_sql)
    assert any(row.status != "succeeded" for row in after_kill)

    # Let every orphaned lease expire before the second worker starts.
    await asyncio.sleep(2.5)

    second_args = ("--once", "--concurrency", "4", "--lease-seconds", "2", "--poll-seconds", "0.2")

    rounds = 0

    async def drain_round() -> bool:
        """Make retry delays due now, run one --once drain; True when every job succeeded."""
        nonlocal rounds
        rounds += 1
        await owner_sql(
            owner_engine,
            org_id,
            "UPDATE background_jobs SET run_at = now() WHERE kind = 'send_email' "
            "AND status = 'queued'",
        )
        # A fresh process restarts its rng, so each round gets its own seed (still deterministic);
        # one shared seed would repeat the same faults on the same retried job until it dies.
        round_env = {**env, "EMAIL_FLAKY_SEED": str(7 + rounds)}
        with running_worker(*second_args, **round_env) as second:
            assert await asyncio.to_thread(second.wait, 60) == 0
        rows = await owner_sql(owner_engine, org_id, job_sql)
        return all(row.status == "succeeded" for row in rows)

    # Backoff (30 s first retry) is skipped by resetting run_at; the rounds are bounded.
    assert await wait_until(drain_round, DRAIN_DEADLINE_SECONDS, interval=0.2), Counter(
        row.status for row in await owner_sql(owner_engine, org_id, job_sql)
    )

    jobs = await owner_sql(owner_engine, org_id, job_sql)
    assert len(jobs) == EMAIL_COUNT
    assert {job.status for job in jobs} == {"succeeded"}
    store = await owner_sql(
        owner_engine, org_id, "SELECT idempotency_key, message_id FROM email_mock_deliveries"
    )
    # The idempotent provider stored each key exactly once, despite resends after the crash.
    assert len(store) == EMAIL_COUNT
    assert {row.idempotency_key for row in store} == keys
    # Every message reached Mailpit at least once (resends in the crash window may add copies).
    delivered = Counter({key: mailpit.count_by_message_id(message_id_for(key)) for key in keys})
    assert all(delivered[key] >= 1 for key in keys), delivered
    total = len(mailpit.messages())
    print(f"mailpit duplicates from the crash window: {total - EMAIL_COUNT}")
