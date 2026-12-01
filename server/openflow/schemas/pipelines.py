"""Response models of the pipeline version endpoint."""

from typing import Any
from uuid import UUID

from pydantic import BaseModel


class FormOut(BaseModel):
    """One stage form of a pipeline version."""

    key: str
    title: str
    json_schema: dict[str, Any]
    ui_schema: dict[str, Any]


class PipelineVersionOut(BaseModel):
    """A published version: the definition JSON (by alias) and its forms."""

    id: UUID
    definition: dict[str, Any]
    forms: list[FormOut]
