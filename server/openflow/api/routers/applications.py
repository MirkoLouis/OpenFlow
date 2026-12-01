"""Application endpoints: create and move."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from openflow.core.authz import Principal, require
from openflow.core.db import DbSession
from openflow.schemas.applications import ApplicationCreate, ApplicationOut
from openflow.schemas.moves import MoveRequest, MoveResult
from openflow.services import applications as applications_service
from openflow.services import moves as moves_service

router = APIRouter(prefix="/applications", tags=["applications"])


@router.post("", status_code=201)
async def create_application(
    body: ApplicationCreate,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("candidate.create"))],
) -> ApplicationOut:
    """Apply a candidate to an open job (the job's pipeline version is pinned)."""
    return await applications_service.create_application(session, principal, body)


@router.post("/{application_id}/moves")
async def move_application(
    application_id: UUID,
    body: MoveRequest,
    session: DbSession,
    # The move permission depends on the target, so the service checks it; view is the floor.
    principal: Annotated[Principal, Depends(require("application.view"))],
) -> MoveResult:
    """Move an application to another stage (version, transition, permission and gate checked)."""
    return await moves_service.move_application(
        session,
        principal,
        application_id=application_id,
        to_stage=body.to_stage,
        expected_version=body.expected_version,
        reason=body.reason,
        override_gate=body.override_gate,
    )
