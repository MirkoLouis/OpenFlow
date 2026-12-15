"""DOCX rendering in the sandbox and the cached template loader."""

import base64
import io
import zipfile
from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import pytest
from docx import Document
from lxml import etree
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.actions.context import TemplateContext
from openflow.core import error_catalog
from openflow.core.errors import AppError
from openflow.documents.render import TEMPLATE_BYTES_CACHE, load_template_bytes, render_docx
from openflow.engine.seeds import load_seed_pipelines
from openflow.repositories import message_templates as templates_repository

ORG_ID = UUID("00000000-0000-7000-8000-0000000000a1")
OTHER_ORG_ID = UUID("00000000-0000-7000-8000-0000000000b2")
VERSION_ID = UUID("00000000-0000-7000-8000-000000000002")
CONTEXT = TemplateContext(
    candidate_full_name="Ada Lovelace",
    candidate_email="ada@c.test",
    job_title="Teacher I",
    job_department="Mathematics",
    org_name="Acme School",
    stage_name="Appointment",
    application_id=UUID("00000000-0000-7000-8000-000000000001"),
    pipeline_version_id=VERSION_ID,
    job_id=UUID("00000000-0000-7000-8000-000000000003"),
)
ISSUED_ON = date(2026, 12, 11)


def docx_with_text(text: str) -> bytes:
    """A one-paragraph DOCX holding `text` verbatim."""
    document = Document()
    document.add_paragraph(text)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def document_xml(docx: bytes) -> str:
    """The word/document.xml part of a DOCX, parsed to prove it is well-formed XML."""
    with zipfile.ZipFile(io.BytesIO(docx)) as package:
        raw = package.read("word/document.xml")
    etree.fromstring(raw)
    return raw.decode("utf-8")


def test_render_fills_all_variables() -> None:
    """Every documented variable ends up in the rendered document."""
    template = docx_with_text(
        "{{ candidate.full_name }} | {{ job.title }} | {{ job.department }} | {{ org.name }} | "
        "{{ stage.name }} | {{ application.id }} | {{ issued_on }}"
    )
    xml = document_xml(render_docx(template, CONTEXT, ISSUED_ON))
    for value in (
        "Ada Lovelace",
        "Teacher I",
        "Mathematics",
        "Acme School",
        "Appointment",
        str(CONTEXT.application_id),
        "2026-12-11",
    ):
        assert value in xml, value


def test_render_escapes_xml_and_treats_values_as_data() -> None:
    """Markup and Jinja syntax inside values are text, not XML nor template code."""
    hostile = replace(CONTEXT, candidate_full_name="Ana <b>&amp; {{ 7*7 }}")
    xml = document_xml(
        render_docx(docx_with_text("Dear {{ candidate.full_name }}"), hostile, ISSUED_ON)
    )
    assert "Ana &lt;b&gt;&amp;amp; {{ 7*7 }}" in xml
    assert "49" not in xml


def test_render_undefined_variable_is_template_error() -> None:
    """An unknown attribute of a known variable fails instead of rendering empty."""
    template = docx_with_text("Mail {{ candidate.email }}")
    with pytest.raises(AppError) as raised:
        render_docx(template, CONTEXT, ISSUED_ON)
    assert raised.value.spec is error_catalog.DOCUMENT_TEMPLATE_ERROR
    # Jinja's message (which names the attribute) never reaches the details.
    assert raised.value.details == {"line": None}


def test_render_sandbox_violation_is_template_error() -> None:
    """Dunder access is blocked by the sandbox and reported as a template error."""
    template = docx_with_text("{{ candidate.__class__ }}")
    with pytest.raises(AppError) as raised:
        render_docx(template, CONTEXT, ISSUED_ON)
    assert raised.value.spec is error_catalog.DOCUMENT_TEMPLATE_ERROR


@pytest.mark.parametrize("expression", ["1/0", '"a" + 1'])
def test_render_runtime_failure_is_template_error(expression: str) -> None:
    """Non-Jinja runtime errors (ZeroDivisionError, TypeError) stay inside the taxonomy."""
    with pytest.raises(AppError) as raised:
        render_docx(docx_with_text("{{ " + expression + " }}"), CONTEXT, ISSUED_ON)
    assert raised.value.spec is error_catalog.DOCUMENT_TEMPLATE_ERROR
    assert raised.value.details == {"line": None}


def test_render_syntax_error_reports_only_the_line() -> None:
    """A Jinja syntax error exposes a line number and nothing of its message."""
    with pytest.raises(AppError) as raised:
        render_docx(docx_with_text("Dear {{ candidate.full_name "), CONTEXT, ISSUED_ON)
    assert raised.value.spec is error_catalog.DOCUMENT_TEMPLATE_ERROR
    assert set(cast(dict[str, Any], raised.value.details)) == {"line"}


def test_render_corrupt_docx_is_template_error() -> None:
    """Bytes that are not a DOCX package are a template error."""
    with pytest.raises(AppError) as raised:
        render_docx(b"not a zip", CONTEXT, ISSUED_ON)
    assert raised.value.spec is error_catalog.DOCUMENT_TEMPLATE_ERROR


def test_render_seed_template_succeeds() -> None:
    """The shipped appointment paper renders with the documented variables."""
    seed = next(seed for seed in load_seed_pipelines() if seed.slug == "deped_teacher_1")
    xml = document_xml(render_docx(seed.documents["appointment_paper"].docx, CONTEXT, ISSUED_ON))
    assert "Ada Lovelace" in xml


class RepositorySpy:
    """Stands in for get_template: counts reads and returns a stored DOCX row (or None)."""

    def __init__(self, docx: bytes | None) -> None:
        self.calls = 0
        self._docx = docx

    async def __call__(self, session: object, version_id: UUID, kind: str, key: str) -> Any:
        """Record the read and return a row-like object."""
        self.calls += 1
        assert (version_id, kind, key) == (VERSION_ID, "document", "paper")
        if self._docx is None:
            return None
        return SimpleNamespace(content={"docx_base64": base64.b64encode(self._docx).decode()})


async def test_template_bytes_cached_per_org(monkeypatch: pytest.MonkeyPatch) -> None:
    """The second load of the same org makes no read; another org reads for itself."""
    TEMPLATE_BYTES_CACHE.clear()
    spy = RepositorySpy(b"PK-template")
    monkeypatch.setattr(templates_repository, "get_template", spy)
    session = cast(AsyncSession, None)
    first = await load_template_bytes(session, ORG_ID, VERSION_ID, "paper")
    second = await load_template_bytes(session, ORG_ID, VERSION_ID, "paper")
    assert first == second == b"PK-template"
    assert spy.calls == 1
    await load_template_bytes(session, OTHER_ORG_ID, VERSION_ID, "paper")
    assert spy.calls == 2


async def test_missing_template_row_is_template_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """No document row for the version and key is document.template_missing."""
    TEMPLATE_BYTES_CACHE.clear()
    monkeypatch.setattr(templates_repository, "get_template", RepositorySpy(None))
    with pytest.raises(AppError) as raised:
        await load_template_bytes(cast(AsyncSession, None), ORG_ID, VERSION_ID, "paper")
    assert raised.value.spec is error_catalog.DOCUMENT_TEMPLATE_MISSING
