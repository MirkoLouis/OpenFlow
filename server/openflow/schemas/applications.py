"""Request and response models of the application endpoints."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ApplicationCreate(BaseModel):
    """Body of POST /api/applications; the pipeline version always comes from the job."""

    job_id: UUID
    candidate_id: UUID


class ApplicationOut(BaseModel):
    """An application as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_id: UUID
    candidate_id: UUID
    pipeline_version_id: UUID
    current_stage_key: str
    version: int
    created_by: UUID | None
    created_at: datetime
    updated_at: datetime
