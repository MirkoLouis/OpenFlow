"""Load DOCX templates (cached per org) and fill them in a sandboxed Jinja environment."""

import base64
import binascii
from datetime import date
from uuid import UUID

from jinja2 import StrictUndefined, TemplateSyntaxError
from jinja2.sandbox import SandboxedEnvironment
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.actions.context import TemplateContext
from openflow.core import error_catalog
from openflow.core.cache import OrgCache
from openflow.core.errors import AppError
from openflow.documents.docx import render_with
from openflow.repositories import message_templates as templates_repository

DOCUMENT_KIND = "document"

# Template versions are immutable, so entries never go stale; keyed by (version id, key).
TEMPLATE_BYTES_CACHE: OrgCache[bytes] = OrgCache("document_templates", maxsize=64, ttl=None)


async def load_template_bytes(
    session: AsyncSession, org_id: UUID, pipeline_version_id: UUID, key: str
) -> bytes:
    """The DOCX bytes of a version's document template, read once per org and cached."""

    async def read_template() -> bytes:
        """Read and decode the stored template row."""
        row = await templates_repository.get_template(
            session, pipeline_version_id, DOCUMENT_KIND, key
        )
        if row is None:
            raise AppError(error_catalog.DOCUMENT_TEMPLATE_MISSING, "Document template not found")
        try:
            return base64.b64decode(row.content["docx_base64"], validate=True)
        except KeyError, TypeError, binascii.Error:
            raise AppError(
                error_catalog.DOCUMENT_TEMPLATE_ERROR, "Stored document template is unreadable"
            ) from None

    return await TEMPLATE_BYTES_CACHE.get_or_load(org_id, (pipeline_version_id, key), read_template)


def render_docx(template: bytes, context: TemplateContext, issued_on: date) -> bytes:
    """Fill the template; any Jinja or package problem is a template error without its text."""
    variables = {**context.as_template_variables(), "issued_on": issued_on.isoformat()}
    environment = SandboxedEnvironment(undefined=StrictUndefined)
    try:
        return render_with(template, variables, environment)
    except Exception as error:
        # Template code can fail any way (ZeroDivisionError, TypeError, ...), and Jinja's
        # message may quote template text or values: only the line number is exposed.
        line = error.lineno if isinstance(error, TemplateSyntaxError) else None
        raise AppError(
            error_catalog.DOCUMENT_TEMPLATE_ERROR,
            "The document template could not be rendered",
            {"line": line},
        ) from None
