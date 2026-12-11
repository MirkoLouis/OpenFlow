"""Document service: list an application's documents and locate a PDF for download."""

from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import error_catalog
from openflow.core.authz import Principal
from openflow.core.errors import AppError
from openflow.documents.storage import resolve_inside
from openflow.models.document import Document
from openflow.repositories import documents as documents_repository
from openflow.schemas.documents import PDF_MEDIA_TYPE, DocumentOut
from openflow.services import scope

VIEW_PERMISSION = "document.view"


def to_document_out(document: Document) -> DocumentOut:
    """Map a row to its response model; the storage path and digest stay server side."""
    download_url = f"/api/documents/{document.id}/download"
    return DocumentOut(
        id=document.id,
        application_id=document.application_id,
        template_key=document.template_key,
        media_type=document.media_type,
        size=document.size,
        created_at=document.created_at,
        download_url=download_url,
        preview_url=download_url if document.media_type == PDF_MEDIA_TYPE else None,
    )


async def list_documents(
    session: AsyncSession, principal: Principal, application_id: UUID
) -> list[DocumentOut]:
    """The application's documents, newest first, when the application is in scope."""
    await scope.assert_application_in_scope(session, principal, VIEW_PERMISSION, application_id)
    rows = await documents_repository.list_for_application(session, application_id)
    return [to_document_out(row) for row in rows]


async def open_document(
    session: AsyncSession, principal: Principal, document_id: UUID, base: Path
) -> tuple[Document, Path]:
    """Load the row, check its application's scope and return the PDF path inside the base."""
    document = await documents_repository.get_document(session, document_id)
    # No row: missing or another org's (RLS).
    if document is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND, "Document not found")
    await scope.assert_application_in_scope(
        session, principal, VIEW_PERMISSION, document.application_id
    )
    # A path that leaves the base raises file_missing inside resolve_inside.
    path = resolve_inside(base, document.storage_path)
    if not path.is_file():
        raise AppError(error_catalog.DOCUMENT_FILE_MISSING, "Document file not found")
    return document, path
