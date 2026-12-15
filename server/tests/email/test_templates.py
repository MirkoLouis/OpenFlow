"""Sandboxed email rendering and the org-keyed compiled-template cache."""

import traceback
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.actions.context import TemplateContext
from openflow.core.db import session_factory_for, set_org_context
from openflow.core.errors import AppError
from openflow.email import templates
from openflow.email.templates import load_compiled, render_email
from openflow.repositories import message_templates as templates_repository
from tests.conftest import SeededUser

TEMPLATE = {
    "subject": "Re: {{ job.title }}",
    "html": "<p>{{ candidate.full_name }} / {{ org.name }} / {{ job.department }}</p>",
    "text": "{{ candidate.full_name }} / {{ stage.name }} / {{ application.id }}",
}


def make_context(**overrides: object) -> TemplateContext:
    """A sample context; keyword overrides replace single fields."""
    fields: dict[str, object] = {
        "candidate_full_name": "Ada Lovelace",
        "candidate_email": "ada@c.test",
        "job_title": "Teacher I",
        "job_department": "Math",
        "org_name": "Acme School",
        "stage_name": "Screening",
        "application_id": UUID("00000000-0000-7000-8000-000000000001"),
        "pipeline_version_id": UUID("00000000-0000-7000-8000-000000000002"),
        "job_id": UUID("00000000-0000-7000-8000-000000000003"),
    }
    fields.update(overrides)
    return TemplateContext(**fields)  # type: ignore[arg-type]


def test_render_fills_all_variables() -> None:
    """Every documented variable reaches the subject, html and text parts."""
    rendered = render_email(TEMPLATE, make_context())
    assert rendered.subject == "Re: Teacher I"
    assert rendered.html == "<p>Ada Lovelace / Acme School / Math</p>"
    assert rendered.text == "Ada Lovelace / Screening / 00000000-0000-7000-8000-000000000001"


def test_render_treats_values_as_data() -> None:
    """Template syntax inside a value is output literally, never compiled."""
    rendered = render_email(TEMPLATE, make_context(candidate_full_name="{{ 7*7 }}"))
    assert "{{ 7*7 }}" in rendered.text
    assert "49" not in rendered.text
    assert "49" not in rendered.html


def test_render_escapes_html_part_only() -> None:
    """Markup in a value is escaped in the html part and untouched in text and subject."""
    payload = "<b>x</b> & y"
    template = {
        "subject": "{{ candidate.full_name }}",
        "html": "{{ candidate.full_name }}",
        "text": "{{ candidate.full_name }}",
    }
    rendered = render_email(template, make_context(candidate_full_name=payload))
    assert rendered.html == "&lt;b&gt;x&lt;/b&gt; &amp; y"
    assert rendered.text == payload
    assert rendered.subject == payload


def test_subject_newlines_collapse() -> None:
    """A newline smuggled into the subject becomes a space (header injection)."""
    rendered = render_email(TEMPLATE, make_context(job_title="Teacher\r\nBcc: evil@example.com\nX"))
    assert "\n" not in rendered.subject and "\r" not in rendered.subject
    assert rendered.subject.startswith("Re: Teacher")


def test_undefined_variable_is_template_error() -> None:
    """An unknown variable raises email.template_error and never leaks a value."""
    template = {**TEMPLATE, "text": "{{ candidate.nickname }} {{ nothing_here }}"}
    with pytest.raises(AppError) as caught:
        render_email(template, make_context(candidate_full_name="SECRET-NAME"))
    assert caught.value.code == "email.template_error"
    assert "SECRET-NAME" not in str(caught.value.message) + str(caught.value.details)


def test_syntax_error_is_template_error() -> None:
    """A syntax error raises email.template_error with the line number."""
    with pytest.raises(AppError) as caught:
        render_email({**TEMPLATE, "html": "ok\n{% if %}"}, make_context())
    assert caught.value.code == "email.template_error"
    assert caught.value.details is not None and caught.value.details["line"] == 2


def test_sandbox_blocks_unsafe_attribute_access() -> None:
    """The sandbox refuses dunder access, reported as a template error."""
    with pytest.raises(AppError) as caught:
        render_email({**TEMPLATE, "text": "{{ candidate.__class__.__mro__ }}"}, make_context())
    assert caught.value.code == "email.template_error"


async def test_missing_template_is_template_missing(
    app_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """An unknown key (or version) raises email.template_missing."""
    async with session_factory_for(app_engine)() as session, session.begin():
        await set_org_context(session, org_a.org_id)
        with pytest.raises(AppError) as caught:
            await load_compiled(session, org_a.org_id, uuid4(), "acknowledgement")
    assert caught.value.code == "email.template_missing"


async def test_compiled_template_cached_per_org(
    app_engine: AsyncEngine, org_a: SeededUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second load of the same version and key makes no database read."""
    async with session_factory_for(app_engine)() as session, session.begin():
        await set_org_context(session, org_a.org_id)
        version_id = (
            await session.execute(text("SELECT pipeline_version_id FROM message_templates LIMIT 1"))
        ).scalar_one()
        reads: list[object] = []
        original = templates_repository.get_template

        async def spy(*args: object, **kwargs: object) -> object:
            """Count repository reads, then delegate."""
            reads.append(args)
            return await original(*args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(templates_repository, "get_template", spy)
        first = await load_compiled(session, org_a.org_id, version_id, "acknowledgement")
        second = await load_compiled(session, org_a.org_id, version_id, "acknowledgement")
        assert len(reads) == 1
        assert first is second
        # The compiled pair renders like a stored template.
        rendered = templates.render_compiled(first, make_context())
        assert "Teacher I" in rendered.subject


def test_template_error_chain_is_suppressed() -> None:
    """The 500 error is logged with its cause, so no Jinja exception may be chained to it."""
    # Built at runtime so the test's own source lines in the traceback never contain it.
    secret = "-".join(["SECRET", "NAME"])
    with pytest.raises(AppError) as caught:
        render_email(
            {**TEMPLATE, "text": "{{ candidate[candidate.full_name] }}"},
            make_context(candidate_full_name=secret),
        )
    error = caught.value
    assert error.__cause__ is None
    assert error.__suppress_context__ is True
    assert secret not in "".join(traceback.format_exception(error))


@pytest.mark.parametrize(
    "expression",
    ["{{ candidate[candidate.full_name] }}", "{{ candidate|attr(candidate.full_name) }}"],
)
def test_template_error_never_leaks_context_values(expression: str) -> None:
    """A template that makes Jinja echo a value in its message still leaks nothing."""
    with pytest.raises(AppError) as caught:
        render_email(
            {**TEMPLATE, "text": expression}, make_context(candidate_full_name="SECRET-NAME")
        )
    assert caught.value.code == "email.template_error"
    assert "SECRET-NAME" not in str(caught.value.message) + str(caught.value.details)
    assert set(caught.value.details or {}) == {"part", "line"}
