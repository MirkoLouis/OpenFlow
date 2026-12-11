"""Document endpoints: download a generated PDF."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse

from openflow.core.authz import Principal, require
from openflow.core.db import DbSession
from openflow.schemas.documents import PDF_MEDIA_TYPE
from openflow.services import documents as documents_service

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("/{document_id}/download")
async def download_document(
    document_id: UUID,
    request: Request,
    session: DbSession,
    principal: Annotated[Principal, Depends(require("document.view"))],
) -> FileResponse:
    """Stream the PDF as an attachment; reads are not audited."""
    base = request.app.state.settings.file_storage_dir
    document, path = await documents_service.open_document(session, principal, document_id, base)
    # nosniff keeps browsers from reinterpreting the bytes as another type; the PDF is
    # authenticated candidate data, so no cache (browser or proxy) may keep a copy.
    return FileResponse(
        path,
        media_type=PDF_MEDIA_TYPE,
        filename=f"{document.template_key}-{document.application_id}.pdf",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )
