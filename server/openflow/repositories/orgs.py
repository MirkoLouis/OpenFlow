"""Org queries."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def insert_org(session: AsyncSession, *, org_id: UUID, name: str, slug: str) -> None:
    """Insert the org row (the tenant context must already be set to org_id)."""
    await session.execute(
        text("INSERT INTO orgs (id, name, slug) VALUES (:org_id, :name, :slug)"),
        {"org_id": org_id, "name": name, "slug": slug},
    )
