"""Worker core: claim due jobs, run handlers under a lease, record retry or dead-letter."""

import asyncio
import json
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from openflow.core import error_catalog
from openflow.core.db import set_org_context
from openflow.core.errors import AppError, as_app_error, cause_for_log, log_app_error, refine_origin
from openflow.models.background_job import BackgroundJob
from openflow.repositories import job_claims
from openflow.worker.backoff import backoff_seconds
from openflow.worker.handlers import HANDLERS, Handler, JobContext

logger = structlog.get_logger(__name__)

# The renewal task wakes this many times per lease period.
RENEWALS_PER_LEASE = 3


@dataclass(frozen=True)
class WorkerConfig:
    """Tunables of one worker process."""

    worker_id: str
    concurrency: int = 4
    lease: timedelta = timedelta(seconds=120)
    poll_seconds: float = 5.0
    shutdown_grace_seconds: float = 30.0


def error_record(err: AppError) -> dict[str, Any]:
    """The JSON stored as last_error / attempt error (same shape the claim function writes).

    Details may hold values json cannot encode (sets, objects); they are stringified so
    recording a failure can never itself fail.
    """
    record = {
        "code": err.code,
        "kind": err.kind,
        "retryable": err.retryable,
        "message": err.message,
        "details": err.details or {},
        "origin": {"module": err.origin.module, "function": err.origin.function},
    }
    # Round-trip through json with a str fallback to get a guaranteed-serialisable dict.
    return json.loads(json.dumps(record, default=str))


def lease_lost_error(job_id: UUID) -> AppError:
    """The error that aborts an attempt whose job another worker took over."""
    return AppError(error_catalog.BACKGROUND_JOB_LEASE_LOST, details={"job_id": str(job_id)})


class Worker:
    """Claims jobs of the handled kinds and runs each in its own transaction under the job's org."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        config: WorkerConfig,
        handlers: Mapping[str, Handler] = HANDLERS,
        rng: random.Random | None = None,
    ) -> None:
        """Keep the collaborators; the handled kinds are exactly the handlers' keys."""
        self.session_factory = session_factory
        self.config = config
        self.handlers = handlers
        self.rng = rng if rng is not None else random.Random()
        # Ids of jobs this worker is running now (the renewal task extends exactly these).
        self.in_flight: set[UUID] = set()
        # Set on shutdown: drain() finishes the current batch and claims no further one.
        self.stopping = False

    async def claim(self) -> list[Any]:
        """Lease due jobs in a short transaction (now() is the transaction start time)."""
        async with self.session_factory() as session, session.begin():
            return await job_claims.claim_jobs(
                session,
                self.config.worker_id,
                list(self.handlers),
                self.config.concurrency,
                self.config.lease,
            )

    async def run_batch(self) -> int:
        """Claim up to `concurrency` jobs and process them concurrently; returns how many."""
        try:
            claimed = await self.claim()
        except (OperationalError, InterfaceError) as error:
            # A database outage must not stop the worker: log it and report an empty batch.
            self.log_failure(error)
            return 0
        # Nothing due: nothing to run or renew.
        if not claimed:
            return 0
        self.in_flight.update(row.id for row in claimed)
        renewal = asyncio.create_task(self.renew_until_cancelled())
        try:
            await asyncio.gather(
                *(self.process_safely(row.id, row.org_id) for row in claimed),
                return_exceptions=True,
            )
        finally:
            # The batch is over: stop renewing before forgetting the ids.
            renewal.cancel()
            await asyncio.gather(renewal, return_exceptions=True)
            self.in_flight.difference_update(row.id for row in claimed)
        return len(claimed)

    async def drain(self) -> int:
        """Run batches until one claims nothing; returns the total number of jobs claimed."""
        total = 0
        # Keep going while batches find work.
        while not self.stopping and (claimed := await self.run_batch()) > 0:
            total += claimed
        return total

    async def shutdown(self, draining: asyncio.Task[int]) -> None:
        """Stop claiming, give in-flight jobs the grace period, then cancel and release the rest."""
        self.stopping = True
        await asyncio.wait({draining}, timeout=self.config.shutdown_grace_seconds)
        # Everything finished within the grace period: nothing to release.
        if draining.done():
            await self.log_drain_outcome(draining)
            return
        # Snapshot before cancelling: the batch forgets its ids as it unwinds.
        abandoned = list(self.in_flight)
        draining.cancel()
        await self.log_drain_outcome(draining)
        await self.release_abandoned(abandoned)

    async def log_drain_outcome(self, draining: asyncio.Task[int]) -> None:
        """Await the drain task; a failure it ended with is logged, never silently dropped."""
        (outcome,) = await asyncio.gather(draining, return_exceptions=True)
        # Cancellation is the expected end of an abandoned drain; anything else is a failure.
        if isinstance(outcome, Exception):
            self.log_failure_safely(outcome)

    async def release_abandoned(self, job_ids: Sequence[UUID]) -> None:
        """Hand cancelled jobs back to the queue; if that fails their leases expire instead."""
        try:
            async with self.session_factory() as session, session.begin():
                await job_claims.release_jobs(session, self.config.worker_id, job_ids)
        except (OperationalError, InterfaceError) as error:
            self.log_failure(error)

    async def process_safely(self, job_id: UUID, org_id: UUID) -> None:
        """Process one job; an unexpected failure is logged and leaves the lease to expire."""
        try:
            await self.process(job_id, org_id)
        except Exception as error:
            self.log_failure_safely(error, job_id=str(job_id), org_id=str(org_id))

    def log_failure_safely(self, error: Exception, **context: Any) -> None:
        """Log a failure; a broken logger must not abort the rest of the batch."""
        try:
            self.log_failure(error, **context)
        except Exception:
            # Last resort: the lease expires and the job is retried; nothing else to do here.
            logger.exception("worker_failure_logging_failed", **context)

    def log_failure(self, error: Exception, **context: Any) -> None:
        """Normalize any failure to the taxonomy and log it with the traceback for 5xx kinds."""
        err = as_app_error(error)
        refine_origin(err)
        cause = cause_for_log(err) or (error if err.status >= 500 else None)
        extra = {"exc_info": cause} if cause else {}
        log_app_error(err, **context, **extra)

    async def process(self, job_id: UUID, org_id: UUID) -> None:
        """Run one claimed job in one transaction and record its outcome, fenced by the lease."""
        try:
            await self.process_in_transaction(job_id, org_id)
        except AppError as err:
            # Losing the lease rolled the whole attempt back; another worker owns the job now.
            if err.code != error_catalog.BACKGROUND_JOB_LEASE_LOST.code:
                raise
            log_app_error(err, job_id=str(job_id), org_id=str(org_id))

    async def process_in_transaction(self, job_id: UUID, org_id: UUID) -> None:
        """The transaction body: load, run the handler in a savepoint, then record the result."""
        async with self.session_factory() as session, session.begin():
            await set_org_context(session, org_id)
            job = await job_claims.load_running_job(session, job_id, self.config.worker_id)
            # The lease expired and someone else claimed it (or it finished): do nothing.
            if job is None:
                raise lease_lost_error(job_id)
            try:
                # The savepoint undoes the handler's writes when it fails.
                async with session.begin_nested():
                    note = await self.handlers[job.kind](session, self.context_of(job))
            except Exception as error:
                await self.record_failure(session, job, error)
                return
            await self.record_success(session, job, note)

    def context_of(self, job: BackgroundJob) -> JobContext:
        """The handler's view of the job."""
        return JobContext(
            job_id=job.id,
            org_id=job.org_id,
            kind=job.kind,
            payload=job.payload,
            idempotency_key=job.idempotency_key,
            attempt=job.attempts,
            application_id=job.application_id,
            source_transition_id=job.source_transition_id,
        )

    async def record_success(
        self, session: AsyncSession, job: BackgroundJob, note: AppError | None
    ) -> None:
        """Fenced success; losing the lease raises so the handler's writes roll back too.

        The handler's note goes on the attempt only: the job itself has no error.
        """
        worker_id = self.config.worker_id
        # No row back means another worker owns the job: abort the whole transaction.
        if not await job_claims.mark_succeeded(session, job.id, worker_id, job.attempts):
            raise lease_lost_error(job.id)
        await job_claims.insert_attempt(
            session,
            job=job,
            worker_id=worker_id,
            outcome="succeeded",
            started_at=job.updated_at,
            error=error_record(note) if note is not None else None,
        )

    async def record_failure(
        self, session: AsyncSession, job: BackgroundJob, error: Exception
    ) -> None:
        """Requeue with backoff when retryable and attempts remain, else dead-letter."""
        worker_id = self.config.worker_id
        err = as_app_error(error)
        refine_origin(err)
        self.log_failure(err, job_id=str(job.id), org_id=str(job.org_id))
        record = error_record(err)
        # Retry only errors marked retryable and only while attempts remain.
        if err.retryable and job.attempts < job.max_attempts:
            delay = backoff_seconds(job.attempts, self.rng)
            fenced = await job_claims.requeue_failed(
                session, job.id, worker_id, job.attempts, record, delay
            )
        else:
            fenced = await job_claims.mark_dead(session, job.id, worker_id, job.attempts, record)
        # Lost the lease while failing: the new owner records its own outcome.
        if not fenced:
            raise lease_lost_error(job.id)
        await job_claims.insert_attempt(
            session,
            job=job,
            worker_id=worker_id,
            outcome="failed",
            started_at=job.updated_at,
            error=record,
        )

    async def renew_leases(self) -> None:
        """Extend the lease of every in-flight job (own short transaction)."""
        # Snapshot the ids without awaiting in between.
        job_ids: Sequence[UUID] = list(self.in_flight)
        if not job_ids:
            return
        async with self.session_factory() as session, session.begin():
            await job_claims.extend_leases(
                session, self.config.worker_id, job_ids, self.config.lease
            )

    async def renew_until_cancelled(self) -> None:
        """Renew every lease/3 while a batch is in flight; any failure is logged, not fatal."""
        interval = self.config.lease.total_seconds() / RENEWALS_PER_LEASE
        # Runs until the batch cancels it.
        while True:
            await asyncio.sleep(interval)
            try:
                await self.renew_leases()
            except Exception as error:
                # Any failure is logged and renewal continues; only cancellation ends the loop.
                self.log_failure_safely(error)
