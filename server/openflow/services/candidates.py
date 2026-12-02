"""Candidates: creation with duplicate detection and scoped, field-masked reads."""

from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit
from openflow.core.authz import Principal
from openflow.core.db import violated_constraint
from openflow.core.errors import Conflict, NotFound
from openflow.models.candidate import Candidate
from openflow.repositories import candidates as candidates_repository
from openflow.schemas.candidates import CandidateCreate, CandidateOut
from openflow.services import scope

DUPLICATE_EMAIL_INDEX = "ux_candidates_org_email"
SENSITIVE_PERMISSION = "candidate.view_sensitive"


def to_candidate_out(principal: Principal, candidate: Candidate) -> CandidateOut:
    """Build the response; email and phone stay null without candidate.view_sensitive."""
    sensitive = principal.has(SENSITIVE_PERMISSION)
    return CandidateOut(
        id=candidate.id,
        full_name=candidate.full_name,
        email=candidate.email if sensitive else None,
        phone=candidate.phone if sensitive else None,
        created_by=candidate.created_by,
        created_at=candidate.created_at,
    )


async def duplicate_error(session: AsyncSession, email: str) -> Conflict:
    """The 409 for a taken email, naming the existing candidate."""
    existing_id = await candidates_repository.find_id_by_email(session, email)
    return Conflict(
        "A candidate with this email already exists",
        {"candidate_id": None if existing_id is None else str(existing_id)},
        code="duplicate_candidate",
    )


async def create_candidate(
    session: AsyncSession, principal: Principal, body: CandidateCreate
) -> CandidateOut:
    """Insert a candidate; a case-insensitive duplicate email is 409 duplicate_candidate."""
    try:
        # The savepoint keeps the outer transaction usable for the duplicate lookup.
        async with session.begin_nested():
            candidate = await candidates_repository.insert_candidate(
                session,
                org_id=principal.org_id,
                full_name=body.full_name,
                email=body.email,
                phone=body.phone,
                created_by=principal.user_id,
            )
    except IntegrityError as error:
        if violated_constraint(error) != DUPLICATE_EMAIL_INDEX or body.email is None:
            raise
        raise await duplicate_error(session, body.email) from error
    await audit.record(
        session,
        org_id=principal.org_id,
        actor_id=principal.user_id,
        action="candidate.create",
        entity_type="candidate",
        entity_id=candidate.id,
    )
    return to_candidate_out(principal, candidate)


async def get_candidate(
    session: AsyncSession, principal: Principal, candidate_id: UUID
) -> CandidateOut:
    """One candidate inside the candidate.view scope, sensitive fields masked as needed."""
    await scope.assert_candidate_in_scope(session, principal, "candidate.view", candidate_id)
    candidate = await candidates_repository.get_candidate(session, candidate_id)
    if candidate is None:
        raise NotFound("Candidate not found")
    return to_candidate_out(principal, candidate)
