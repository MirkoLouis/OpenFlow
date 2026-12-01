"""Application endpoints: create."""

from typing import Annotated

from fastapi import APIRouter, Depends

from openflow.core.authz import Principal, require
from openflow.core.db import DbSession
from openflow.schemas.applications import ApplicationCreate, ApplicationOut
from openflow.services import applications as applications_service

router = APIRouter(prefix="/applications", tags=["applications"])


@router.post("", status_code=201)
async def create_application(
    body: ApplicationCreate,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("candidate.create"))],
) -> ApplicationOut:
    """Apply a candidate to an open job (the job's pipeline version is pinned)."""
    return await applications_service.create_application(session, principal, body)
