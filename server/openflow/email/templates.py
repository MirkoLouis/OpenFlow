"""Sandboxed rendering of email templates, with a compiled-template cache per org.

Jinja only compiles the template source. Context values are passed as data and never compiled,
so a candidate named "{{ 7*7 }}" renders literally. Errors carry the part and line number or the
undefined variable's name, never a context value.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import TracebackType
from uuid import UUID

import jinja2
from jinja2.sandbox import SandboxedEnvironment
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import error_catalog
from openflow.core.cache import OrgCache
from openflow.core.errors import AppError
from openflow.repositories import message_templates as templates_repository

# Parts of an email template, in the order they are compiled and rendered.
PART_NAMES = ("subject", "html", "text")
# Any line break in the subject becomes a space, so a value cannot inject headers.
LINE_BREAKS = re.compile(r"[\r\n]+")

# HTML is autoescaped; subject and text are plain text. Undefined variables raise.
HTML_ENVIRONMENT = SandboxedEnvironment(autoescape=True, undefined=jinja2.StrictUndefined)
PLAIN_ENVIRONMENT = SandboxedEnvironment(autoescape=False, undefined=jinja2.StrictUndefined)


@dataclass(frozen=True)
class RenderedEmail:
    """The three rendered parts of an email."""

    subject: str
    html: str
    text: str


@dataclass(frozen=True)
class EmailContext:
    """The values available to templates as candidate, job, org, stage and application."""

    candidate_full_name: str
    job_title: str
    job_department: str | None
    org_name: str
    stage_name: str
    application_id: UUID

    def as_template_variables(self) -> dict[str, dict[str, object]]:
        """The nested mappings the templates read (candidate.full_name, job.title, ...)."""
        return {
            "candidate": {"full_name": self.candidate_full_name},
            "job": {"title": self.job_title, "department": self.job_department},
            "org": {"name": self.org_name},
            "stage": {"name": self.stage_name},
            "application": {"id": str(self.application_id)},
        }


@dataclass(frozen=True)
class CompiledEmail:
    """The compiled templates of one email, cached so parsing happens once."""

    subject: jinja2.Template
    html: jinja2.Template
    text: jinja2.Template


# Compiled emails per org, keyed by (pipeline version, template key); versions are immutable.
TEMPLATE_CACHE: OrgCache[CompiledEmail] = OrgCache("email_templates", maxsize=256, ttl=None)


def template_error(part: str, line: int | None, detail: str | None = None) -> AppError:
    """An email.template_error naming the part and line, plus a value-free detail."""
    details: dict[str, object] = {"part": part, "line": line}
    # The detail is Jinja's own message, which names variables but never values.
    if detail is not None:
        details["detail"] = detail
    return AppError(error_catalog.EMAIL_TEMPLATE_ERROR, details=details)


def template_line(traceback: TracebackType | None) -> int | None:
    """The line of the innermost template frame in a traceback, if any."""
    line: int | None = None
    # Compiled template frames have the filename "<template>".
    while traceback is not None:
        if traceback.tb_frame.f_code.co_filename == "<template>":
            line = traceback.tb_lineno
        traceback = traceback.tb_next
    return line


def compile_part(part: str, source: str) -> jinja2.Template:
    """Compile one part with the environment that matches its escaping rules."""
    environment = HTML_ENVIRONMENT if part == "html" else PLAIN_ENVIRONMENT
    try:
        return environment.from_string(source)
    except jinja2.TemplateSyntaxError as error:
        raise template_error(part, error.lineno) from error
    except jinja2.TemplateError as error:
        raise template_error(part, None) from error


def compile_email(template: Mapping[str, str]) -> CompiledEmail:
    """Compile the subject, html and text sources of a stored template."""
    compiled: dict[str, jinja2.Template] = {}
    # A missing part is a template defect, reported like any other.
    for part in PART_NAMES:
        source = template.get(part)
        if not isinstance(source, str):
            raise template_error(part, None, "part is missing")
        compiled[part] = compile_part(part, source)
    return CompiledEmail(**compiled)


def render_part(part: str, template: jinja2.Template, variables: Mapping[str, object]) -> str:
    """Render one compiled part; undefined variables and sandbox violations are errors."""
    try:
        return template.render(variables)
    except jinja2.UndefinedError as error:
        # Jinja's message names the missing variable or attribute, not any value.
        raise template_error(part, template_line(error.__traceback__), error.message) from error
    except jinja2.TemplateError as error:
        raise template_error(part, template_line(error.__traceback__)) from error


def render_compiled(compiled: CompiledEmail, context: EmailContext) -> RenderedEmail:
    """Render a compiled email with the context."""
    variables = context.as_template_variables()
    subject = render_part("subject", compiled.subject, variables)
    return RenderedEmail(
        subject=LINE_BREAKS.sub(" ", subject),
        html=render_part("html", compiled.html, variables),
        text=render_part("text", compiled.text, variables),
    )


def render_email(template: Mapping[str, str], context: EmailContext) -> RenderedEmail:
    """Compile and render a stored template (content jsonb) with the context."""
    return render_compiled(compile_email(template), context)


async def load_compiled(
    session: AsyncSession, org_id: UUID, pipeline_version_id: UUID, key: str
) -> CompiledEmail:
    """The compiled email of a version, from the cache or the database (email.template_missing)."""

    async def load() -> CompiledEmail:
        """Read the stored template and compile it."""
        template = await templates_repository.get_template(
            session, pipeline_version_id, "email", key
        )
        if template is None:
            raise AppError(
                error_catalog.EMAIL_TEMPLATE_MISSING,
                details={"pipeline_version_id": str(pipeline_version_id), "key": key},
            )
        return compile_email(template.content)

    return await TEMPLATE_CACHE.get_or_load(org_id, (pipeline_version_id, key), load)
