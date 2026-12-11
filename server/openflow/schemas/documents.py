"""Response model of the document endpoints (never exposes storage_path or sha256)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

PDF_MEDIA_TYPE = "application/pdf"


class DocumentOut(BaseModel):
    """One generated document with the URLs the UI downloads and previews it from."""

    id: UUID
    application_id: UUID
    template_key: str
    media_type: str
    size: int
    created_at: datetime
    download_url: str
    # The same URL while the document is a PDF (pdf.js renders it); None otherwise.
    preview_url: str | None
