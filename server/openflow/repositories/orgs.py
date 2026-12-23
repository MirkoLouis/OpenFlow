"""Org queries."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def insert_org(session: AsyncSession, *, org_id: UUID, name: str, slug: str) -> None:
    """Insert the org row (the tenant context must already be set to org_id)."""
    await session.execute(
        text("INSERT INTO orgs (id, name, slug) VALUES (:org_id, :name, :slug)"),
        {"org_id": org_id, "name": name, "slug": slug},
    )


async def lock_org(session: AsyncSession, org_id: UUID) -> None:
    """Hold the org's row until commit, so that changes to its users happen one at a time."""
    # Not FOR UPDATE: every insert that refers to the org takes KEY SHARE on it.
    await session.execute(
        text("SELECT 1 FROM orgs WHERE id = :org_id FOR NO KEY UPDATE"), {"org_id": org_id}
    )


@dataclass(frozen=True)
class OrgSummary:
    """Public fields of an org."""

    id: UUID
    name: str
    slug: str


async def get_org(session: AsyncSession, org_id: UUID) -> OrgSummary:
    """Load the org (the tenant context must already be set to org_id)."""
    result = await session.execute(
        text("SELECT id, name, slug FROM orgs WHERE id = :org_id"), {"org_id": org_id}
    )
    row = result.one()
    return OrgSummary(row.id, row.name, row.slug)
