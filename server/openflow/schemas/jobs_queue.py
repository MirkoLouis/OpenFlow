"""Ops API shapes for the background job queue (never exposes job payloads)."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

JobQueueStatus = Literal["queued", "running", "succeeded", "dead", "cancelled"]
JobQueueKind = Literal[
    "send_email", "generate_document", "notify_role", "remind_after_days", "test_noop"
]


class JobErrorOrigin(BaseModel):
    """Where in the code the recorded error was raised."""

    module: str | None = None
    function: str | None = None


class JobErrorOut(BaseModel):
    """The taxonomy fields of a recorded job error, as stored.

    Only `code` is required so a partially stored error never breaks the ops view.
    """

    code: str
    kind: str | None = None
    retryable: bool | None = None
    message: str | None = None
    details: dict[str, Any] | None = None
    origin: JobErrorOrigin | None = None


class JobOut(BaseModel):
    """One background job; the payload is deliberately not included."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: str
    status: JobQueueStatus
    attempts: int
    max_attempts: int
    run_at: datetime
    locked_until: datetime | None
    application_id: UUID | None
    # The posting the application belongs to (the board route needs it); None without application.
    job_id: UUID | None
    source_transition_id: UUID | None
    last_error: JobErrorOut | None
    created_at: datetime
    # Last claim or retry (not a general modification time).
    updated_at: datetime
    finished_at: datetime | None


class JobAttemptOut(BaseModel):
    """One recorded try of a job."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    attempt: int
    started_at: datetime | None
    finished_at: datetime
    outcome: str
    error: JobErrorOut | None
    worker_id: str | None


class JobListOut(BaseModel):
    """A keyset page of jobs, newest first.

    `counts` has one key per status (zero-filled). It applies every filter except `status`,
    so the status tabs stay meaningful while one status is selected.
    """

    items: list[JobOut]
    next_before: UUID | None
    counts: dict[str, int]


class JobDetailOut(BaseModel):
    """A job with its attempts, oldest first."""

    job: JobOut
    attempts: list[JobAttemptOut]
