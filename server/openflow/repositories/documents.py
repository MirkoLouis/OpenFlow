"""Document queries (tenant context must be set)."""

from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.models.document import Document


async def insert_document(
    session: AsyncSession,
    *,
    id: UUID,
    org_id: UUID,
    application_id: UUID,
    template_key: str,
    storage_path: str,
    media_type: str,
    size: int,
    sha256: str,
    created_by_job_id: UUID,
) -> None:
    """Insert the record of one generated document (the id is chosen by the caller)."""
    await session.execute(
        insert(Document).values(
            id=id,
            org_id=org_id,
            application_id=application_id,
            template_key=template_key,
            storage_path=storage_path,
            media_type=media_type,
            size=size,
            sha256=sha256,
            created_by_job_id=created_by_job_id,
        )
    )


async def list_for_application(session: AsyncSession, application_id: UUID) -> list[Document]:
    """The documents of one application, newest first (id breaks created_at ties)."""
    result = await session.execute(
        select(Document)
        .where(Document.application_id == application_id)
        .order_by(Document.created_at.desc(), Document.id.desc())
    )
    return list(result.scalars().all())


async def get_document(session: AsyncSession, document_id: UUID) -> Document | None:
    """One document by id, or None when it does not exist or belongs to another org."""
    result = await session.execute(select(Document).where(Document.id == document_id))
    return result.scalar_one_or_none()
