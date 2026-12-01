"""Request and response models of the candidate endpoints."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class CandidateCreate(BaseModel):
    """Body of POST /api/candidates."""

    full_name: str = Field(min_length=1)
    email: str | None = None
    phone: str | None = None

    @field_validator("full_name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        """Trim the name and refuse a blank one."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("full_name must not be blank")
        return stripped

    @field_validator("email", "phone")
    @classmethod
    def blank_to_none(cls, value: str | None) -> str | None:
        """Trim; a blank value means "not provided"."""
        if value is None:
            return None
        return value.strip() or None

    @field_validator("email")
    @classmethod
    def check_email_shape(cls, value: str | None) -> str | None:
        """Require a plausible address (one @ with text on both sides)."""
        if value is None:
            return None
        local, _, domain = value.partition("@")
        if not local or not domain or "@" in domain:
            raise ValueError("email is not valid")
        return value


class CandidateOut(BaseModel):
    """A candidate; email and phone are null without candidate.view_sensitive."""

    id: UUID
    full_name: str
    email: str | None
    phone: str | None
    created_by: UUID | None
    created_at: datetime
