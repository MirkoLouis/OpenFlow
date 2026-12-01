"""Response models of the job board and the application detail endpoints."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from openflow.schemas.candidates import CandidateOut
from openflow.schemas.jobs import JobOut
from openflow.schemas.moves import AllowedMove


class BoardCard(BaseModel):
    """One application on the board."""

    id: UUID
    candidate_name: str
    days_in_stage: int
    version: int


class BoardColumn(BaseModel):
    """One stage column with the applications currently in it."""

    stage_key: str
    name: str
    milestone: str
    applications: list[BoardCard]


class BoardOut(BaseModel):
    """The job plus its columns in pipeline order."""

    job: JobOut
    columns: list[BoardColumn]


class ActorOut(BaseModel):
    """The user who made a move."""

    id: UUID
    display_name: str


class HistoryEntry(BaseModel):
    """One stage transition of an application."""

    id: UUID
    from_stage: str | None
    from_stage_name: str | None
    to_stage: str
    to_stage_name: str
    actor: ActorOut | None
    reason: str | None
    gate_overridden: bool
    at: datetime


class CurrentFormOut(BaseModel):
    """The form of the application's current stage, from its pinned version."""

    key: str
    json_schema: dict[str, Any]
    ui_schema: dict[str, Any]


class ApplicationDetailOut(BaseModel):
    """An application with its job, masked candidate, history and the principal's next steps."""

    id: UUID
    version: int
    current_stage_key: str
    current_stage_name: str
    job: JobOut
    candidate: CandidateOut
    history: list[HistoryEntry]
    allowed_moves: list[AllowedMove]
    current_form: CurrentFormOut | None
