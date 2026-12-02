"""Candidate endpoints: create and read."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from openflow.core.authz import Principal, require
from openflow.core.db import DbSession
from openflow.schemas.candidates import CandidateCreate, CandidateOut
from openflow.services import candidates as candidates_service

router = APIRouter(prefix="/candidates", tags=["candidates"])


@router.post("", status_code=201)
async def create_candidate(
    body: CandidateCreate,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("candidate.create"))],
) -> CandidateOut:
    """Create a candidate; a duplicate email is 409 with the existing id."""
    return await candidates_service.create_candidate(session, principal, body)


@router.get("/{candidate_id}")
async def get_candidate(
    candidate_id: UUID,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("candidate.view"))],
) -> CandidateOut:
    """One candidate; email and phone need candidate.view_sensitive."""
    return await candidates_service.get_candidate(session, principal, candidate_id)
