"""Job handler contract and the registry of handlers by job kind."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.worker import test_noop


@dataclass(frozen=True)
class JobContext:
    """What a handler learns about the job it runs (attempt is 1 for the first try)."""

    job_id: UUID
    org_id: UUID
    kind: str
    payload: Mapping[str, Any]
    idempotency_key: str
    attempt: int


# A handler runs inside the job's transaction (tenant context already bound) and returns None.
Handler = Callable[[AsyncSession, JobContext], Awaitable[None]]

# Only kinds listed here are ever claimed by a worker; others stay queued.
HANDLERS: Mapping[str, Handler] = {"test_noop": test_noop.run}
