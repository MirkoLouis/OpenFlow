"""Request and response models of the job endpoints."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

JobStatus = Literal["draft", "open", "closed"]
# Titles are stripped and must keep at least one character (no whitespace-only titles).
JobTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def check_dates_in_order(opens_at: AwareDatetime | None, closes_at: AwareDatetime | None) -> None:
    """Raise ValueError when both dates are set and the job would close before it opens."""
    # A missing date cannot be out of order.
    if opens_at is None or closes_at is None:
        return
    if closes_at < opens_at:
        raise ValueError("closes_at must not be before opens_at")


class JobCreate(BaseModel):
    """Body of POST /api/jobs; the job starts as a draft."""

    title: JobTitle
    department: str | None = None
    location: str | None = None
    headcount: int = Field(default=1, gt=0)
    pipeline_version_id: UUID
    opens_at: AwareDatetime | None = None
    closes_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def check_dates(self) -> Self:
        """closes_at must not precede opens_at."""
        check_dates_in_order(self.opens_at, self.closes_at)
        return self


class JobUpdate(BaseModel):
    """Body of PATCH /api/jobs/{id}: only the fields present are changed."""

    title: JobTitle | None = None
    department: str | None = None
    location: str | None = None
    headcount: int | None = Field(default=None, gt=0)
    status: JobStatus | None = None
    opens_at: AwareDatetime | None = None
    closes_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def reject_null_for_required_fields(self) -> Self:
        """title, headcount and status may be omitted but never set to null."""
        # Only fields the client actually sent can be an explicit null.
        for field in ("title", "headcount", "status"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} must not be null")
        check_dates_in_order(self.opens_at, self.closes_at)
        return self


class JobOut(BaseModel):
    """A job as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    department: str | None
    location: str | None
    headcount: int
    status: JobStatus
    pipeline_version_id: UUID
    opens_at: datetime | None
    closes_at: datetime | None
    created_by: UUID | None
    created_at: datetime


class JobDetailOut(JobOut):
    """A job plus the user ids on its hiring team."""

    team_user_ids: list[UUID]


class TeamIn(BaseModel):
    """Body of PUT /api/jobs/{id}/team."""

    user_ids: list[UUID]


class TeamOut(BaseModel):
    """The job's hiring team after a replacement."""

    user_ids: list[UUID]
