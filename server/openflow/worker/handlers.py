"""Job handler contract and the registry of handlers by job kind."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.actions import generate_document, notify_role, remind_after_days, send_email
from openflow.core.errors import AppError
from openflow.documents.convert import Converter
from openflow.email.backends import EmailBackend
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
    # Set for jobs enqueued by a stage move (the application and the transition behind it).
    application_id: UUID | None = None
    source_transition_id: UUID | None = None


# A handler runs inside the job's transaction (tenant context already bound). It raises to fail;
# a returned AppError is only a note on a successful attempt (why there was nothing to do).
Handler = Callable[[AsyncSession, JobContext], Awaitable[AppError | None]]

# Only kinds listed here are ever claimed by a worker; others stay queued.
HANDLERS: Mapping[str, Handler] = {"test_noop": test_noop.run}


def build_handlers(
    email: EmailBackend | None,
    documents: Converter | None = None,
    storage_dir: Path | None = None,
) -> Mapping[str, Handler]:
    """A new registry; send_email and generate_document are handled only once wired."""
    # These need no settings, so every worker runs them.
    handlers: dict[str, Handler] = {
        "test_noop": test_noop.run,
        "notify_role": notify_role.run,
        "remind_after_days": remind_after_days.run,
    }
    # Bind the backend so the handler keeps the common (session, ctx) shape.
    if email is not None:
        handlers["send_email"] = partial(send_email.run, backend=email)
    # Documents need both the converter and the directory the PDFs are stored in.
    if documents is not None and storage_dir is not None:
        handlers["generate_document"] = partial(
            generate_document.run, converter=documents, storage_dir=storage_dir
        )
    return handlers
