"""Pipeline version endpoint."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from openflow.core.authz import Principal, require
from openflow.core.db import DbSession
from openflow.schemas.pipelines import PipelineVersionOut
from openflow.services import pipelines as pipelines_service

router = APIRouter(prefix="/pipeline-versions", tags=["pipelines"])


@router.get("/{version_id}")
async def get_pipeline_version(
    version_id: UUID,
    session: DbSession,
    _principal: Annotated[Principal, Depends(require("pipeline.view"))],
) -> PipelineVersionOut:
    """A published version: its definition and forms."""
    return await pipelines_service.get_version_view(session, version_id)
