"""The generate_document job handler: render the template, convert to PDF, store and record it."""

import asyncio
import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid7

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.actions.context import load_template_context
from openflow.core import audit
from openflow.documents import render, storage
from openflow.documents.convert import Converter
from openflow.repositories import documents as documents_repository

if TYPE_CHECKING:
    from openflow.worker.handlers import JobContext

PDF_MEDIA_TYPE = "application/pdf"


async def run(
    session: AsyncSession, ctx: JobContext, *, converter: Converter, storage_dir: Path
) -> None:
    """Render the job's template for the application, store the PDF, record and audit it."""
    # Everything is read under the job's org (the session carries the tenant context).
    context = await load_template_context(session, ctx)
    template_key = ctx.payload["action"]["template"]
    template = await render.load_template_bytes(
        session, ctx.org_id, context.pipeline_version_id, template_key
    )
    # DOCX rendering is CPU work: keep it off the event loop.
    docx = await asyncio.to_thread(render.render_docx, template, context, datetime.now(UTC).date())
    pdf = await converter.to_pdf(docx)
    document_id = uuid7()
    relative = f"{ctx.org_id}/{context.application_id}/{document_id}.pdf"
    # The file is written before the row: a retry after a later failure leaves an orphan file,
    # never a row without its file.
    await asyncio.to_thread(storage.write_atomic, storage_dir, relative, pdf)
    digest = hashlib.sha256(pdf).hexdigest()
    await documents_repository.insert_document(
        session,
        id=document_id,
        org_id=ctx.org_id,
        application_id=context.application_id,
        template_key=template_key,
        storage_path=relative,
        media_type=PDF_MEDIA_TYPE,
        size=len(pdf),
        sha256=digest,
        created_by_job_id=ctx.job_id,
    )
    await audit.record(
        session,
        org_id=ctx.org_id,
        actor_id=None,
        action="document.generated",
        entity_type="application",
        entity_id=context.application_id,
        data={
            "job_id": str(ctx.job_id),
            "document_id": str(document_id),
            "template": template_key,
            "sha256": digest,
        },
    )
