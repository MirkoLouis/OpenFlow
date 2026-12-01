"""Candidate queries (tenant context must be set)."""

from uuid import UUID

from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.candidate import Candidate


async def insert_candidate(
    session: AsyncSession,
    *,
    org_id: UUID,
    full_name: str,
    email: str | None,
    phone: str | None,
    created_by: UUID,
) -> Candidate:
    """Insert a candidate and return the stored row."""
    result = await session.execute(
        insert(Candidate)
        .values(org_id=org_id, full_name=full_name, email=email, phone=phone, created_by=created_by)
        .returning(Candidate)
    )
    return result.scalar_one()


async def get_candidate(session: AsyncSession, candidate_id: UUID) -> Candidate | None:
    """The candidate if RLS shows it."""
    result = await session.execute(select(Candidate).where(Candidate.id == candidate_id))
    return result.scalar_one_or_none()


async def find_id_by_email(session: AsyncSession, email: str) -> UUID | None:
    """Id of the candidate with this email (case-insensitive) in the current org."""
    result = await session.execute(
        select(Candidate.id).where(func.lower(Candidate.email) == email.lower())
    )
    return result.scalar_one_or_none()
