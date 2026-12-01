"""Request and response models of the submission endpoints."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel


class SubmissionCreate(BaseModel):
    """Body of POST /api/applications/{id}/submissions."""

    stage_key: str
    data: dict[str, Any]


class EvaluatorOut(BaseModel):
    """The evaluator who filled the form."""

    id: UUID
    display_name: str


class SubmissionOut(BaseModel):
    """A stored submission as returned by the API."""

    id: UUID
    stage_key: str
    form_key: str
    evaluator: EvaluatorOut
    data: dict[str, Any]
    submitted_at: datetime
    updated_at: datetime
