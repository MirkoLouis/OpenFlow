"""The send_email job handler: delivery, retries, dead letters and CLI wiring."""

import random
import subprocess
import sys
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.db import session_factory_for
from openflow.email.backends import FlakyBackend, MockApiBackend, SmtpBackend
from openflow.email.config import EmailSettings
from openflow.worker.handlers import build_handlers
from openflow.worker.runner import Worker, WorkerConfig
from tests.conftest import LoginAs, SeededJobs, seed_application
from tests.email.mailpit import MailpitServer
from tests.test_outbox import jobs_of, post_move
from tests.worker.process_helpers import SERVER_DIR, worker_environment
from tests.worker.test_runner import attempts_of, job_row, owner_sql


class FaultFirstTwo(random.Random):
    """Faults the first two sends (the second one a dropped ack), then lets everything through."""

    def __init__(self) -> None:
        """Start before the first draw."""
        super().__init__(1)
        self.draws = 0

    def random(self) -> float:
        """Below any positive rate for the first two draws, above it afterwards."""
        self.draws += 1
        return 0.0 if self.draws <= 2 else 0.99

    def choice(self, seq: Any) -> Any:
        """A timeout first, then a dropped acknowledgement (delivered, but reported as failed)."""
        wanted = "timeout" if self.draws == 1 else "dropped_ack"
        return next(item for item in seq if item == wanted)


# seed_application stores the candidate address as "<stage>-<tech>@c.test".
CANDIDATE_ADDRESS = "applied-False@c.test"


def smtp_settings(mailpit: MailpitServer) -> EmailSettings:
    """Settings that point the SMTP backend at the test Mailpit."""
    return EmailSettings.from_env(
        {
            "EMAIL_BACKEND": "smtp",
            "SMTP_HOST": "127.0.0.1",
            "SMTP_PORT": str(mailpit.smtp_port),
            "SMTP_FROM": "noreply@openflow.test",
            "SMTP_TLS": "none",
            "EMAIL_TIMEOUT_SECONDS": "3",
        }
    )


def make_worker(app_engine: AsyncEngine, handlers: Any) -> Worker:
    """A worker on the app role with a seeded rng."""
    config = WorkerConfig(worker_id="email-worker", lease=timedelta(seconds=60))
    return Worker(session_factory_for(app_engine), config, handlers=handlers, rng=random.Random(3))


async def move_to_initial_eval(
    login_as: LoginAs, jobs: SeededJobs, owner_engine: AsyncEngine
) -> tuple[UUID, UUID]:
    """Move a fresh DepEd application into initial_eval; return (application id, job id)."""
    application_id, _ = await seed_application(owner_engine, jobs, "applied")
    client = await login_as("hr_admin")
    response = await post_move(client, application_id, "initial_eval")
    assert response.status_code == 200, response.text
    (job,) = await jobs_of(owner_engine, jobs.org_id, application_id)
    return application_id, job.id


async def test_deped_move_to_initial_eval_delivers_one_acknowledgement(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    mailpit: MailpitServer,
) -> None:
    """The move queues the email; one drain delivers exactly one message and audits it."""
    application_id, job_id = await move_to_initial_eval(login_as, jobs_a, owner_engine)
    worker = make_worker(app_engine, build_handlers(SmtpBackend(smtp_settings(mailpit))))
    assert await worker.drain() == 1
    messages = mailpit.messages()
    assert len(messages) == 1
    assert [recipient["Address"] for recipient in messages[0]["To"]] == [CANDIDATE_ADDRESS]
    assert "Teacher I" in messages[0]["Subject"]
    job = await job_row(owner_engine, jobs_a.org_id, job_id)
    assert job.status == "succeeded"
    audit = await owner_sql(
        owner_engine,
        jobs_a.org_id,
        "SELECT * FROM audit_log WHERE action = 'email.sent' AND entity_id = :a",
        a=application_id,
    )
    assert len(audit) == 1
    assert audit[0].actor_id is None
    assert audit[0].data["job_id"] == str(job_id)
    assert audit[0].data["template"] == "acknowledgement"
    assert audit[0].data["message_id"].startswith("<")
    assert "c.test" not in str(audit[0].data)


async def test_flaky_backend_still_delivers_exactly_one(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    mailpit: MailpitServer,
) -> None:
    """Injected faults retry the job; the idempotent provider still delivers one message."""
    _, job_id = await move_to_initial_eval(login_as, jobs_a, owner_engine)

    backend = FlakyBackend(
        MockApiBackend(SmtpBackend(smtp_settings(mailpit)), session_factory_for(app_engine)),
        rate=0.5,
        rng=FaultFirstTwo(),
    )
    worker = make_worker(app_engine, build_handlers(backend))
    # Each drain runs one attempt; force a requeued job due before the next one.
    for _ in range(3):
        await worker.drain()
        await owner_sql(
            owner_engine,
            jobs_a.org_id,
            "UPDATE background_jobs SET run_at = now() - interval '1 second' "
            "WHERE id = :j AND status = 'queued'",
            j=job_id,
        )
    job = await job_row(owner_engine, jobs_a.org_id, job_id)
    assert job.status == "succeeded"
    outcomes = [a.outcome for a in await attempts_of(owner_engine, jobs_a.org_id, job_id)]
    assert outcomes.count("failed") >= 2
    assert outcomes[-1] == "succeeded"
    assert len(mailpit.messages()) == 1
    stored = await owner_sql(
        owner_engine, jobs_a.org_id, "SELECT count(*) AS n FROM email_mock_deliveries"
    )
    assert stored[0].n == 1


async def test_missing_email_dead_letters_no_recipient(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    mailpit: MailpitServer,
) -> None:
    """A candidate without an address dead-letters on the first attempt."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    await owner_sql(
        owner_engine,
        jobs_a.org_id,
        "UPDATE candidates SET email = NULL WHERE id = "
        "(SELECT candidate_id FROM applications WHERE id = :a)",
        a=application_id,
    )
    client = await login_as("hr_admin")
    response = await post_move(client, application_id, "initial_eval")
    assert response.status_code == 200, response.text
    (queued,) = await jobs_of(owner_engine, jobs_a.org_id, application_id)
    worker = make_worker(app_engine, build_handlers(SmtpBackend(smtp_settings(mailpit))))
    await worker.drain()
    job = await job_row(owner_engine, jobs_a.org_id, queued.id)
    assert job.status == "dead"
    assert job.last_error["code"] == "email.no_recipient"
    assert job.attempts == 1
    assert mailpit.messages() == []


async def test_unhandled_until_wired(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
) -> None:
    """Without a backend the send_email kind is not handled, so the job stays queued."""
    _, job_id = await move_to_initial_eval(login_as, jobs_a, owner_engine)
    assert "send_email" not in build_handlers(None)
    assert "test_noop" in build_handlers(None)
    assert await make_worker(app_engine, build_handlers(None)).drain() == 0
    job = await job_row(owner_engine, jobs_a.org_id, job_id)
    assert job.status == "queued"


def test_worker_cli_requires_email_settings() -> None:
    """The worker fails fast without EMAIL_BACKEND, naming the config error."""
    env = worker_environment()
    # The helper supplies a dummy email config; this test needs none.
    for name in ("EMAIL_BACKEND", "SMTP_HOST", "SMTP_PORT", "SMTP_TLS", "SMTP_FROM"):
        env.pop(name, None)
    result = subprocess.run(  # noqa: S603 - fixed interpreter and arguments
        [sys.executable, "-m", "openflow", "worker", "--once"],
        cwd=SERVER_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert "Error [config.missing_setting]" in result.stderr
    assert "EMAIL_BACKEND" in result.stderr
    # config.missing_setting is an internal-kind error, which the CLI maps to exit code 1.
    assert result.returncode == 1
