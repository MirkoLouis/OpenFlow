"""Application endpoints: create, move and stage form submissions."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from openflow.core.authz import Principal, require
from openflow.core.db import DbSession
from openflow.schemas.applications import ApplicationCreate, ApplicationOut
from openflow.schemas.board import ApplicationDetailOut
from openflow.schemas.documents import DocumentOut
from openflow.schemas.moves import MoveRequest, MoveResult
from openflow.schemas.submissions import SubmissionCreate, SubmissionOut
from openflow.services import applications as applications_service
from openflow.services import board as board_service
from openflow.services import documents as documents_service
from openflow.services import moves as moves_service
from openflow.services import submissions as submissions_service

router = APIRouter(prefix="/applications", tags=["applications"])


@router.post("", status_code=201)
async def create_application(
    body: ApplicationCreate,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("candidate.create"))],
) -> ApplicationOut:
    """Apply a candidate to an open job (the job's pipeline version is pinned)."""
    return await applications_service.create_application(session, principal, body)


@router.get("/{application_id}")
async def get_application(
    application_id: UUID,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("application.view"))],
) -> ApplicationDetailOut:
    """One application with its history, allowed moves and current stage form."""
    return await board_service.get_application_detail(session, principal, application_id)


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


@router.get("/{application_id}/documents")
async def list_documents(
    application_id: UUID,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("document.view"))],
) -> list[DocumentOut]:
    """The application's generated documents, newest first."""
    return await documents_service.list_documents(session, principal, application_id)


@router.post("/{application_id}/submissions", status_code=201)
async def submit_form(
    application_id: UUID,
    body: SubmissionCreate,
    response: Response,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("evaluation.submit"))],
) -> SubmissionOut:
    """Submit the current stage's form: 201 when created, 200 when it updated the own row."""
    item, created = await submissions_service.submit(session, principal, application_id, body)
    # The default status is 201; an update of the evaluator's own row answers 200.
    if not created:
        response.status_code = 200
    return item


@router.get("/{application_id}/submissions")
async def list_submissions(
    application_id: UUID,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("evaluation.view_own"))],
) -> list[SubmissionOut]:
    """The principal's own submissions, plus others' when view_others allows."""
    return await submissions_service.list_submissions(session, principal, application_id)
