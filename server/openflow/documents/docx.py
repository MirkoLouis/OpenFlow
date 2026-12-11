"""Typed wrapper around docxtpl, which ships without type information."""
# docxtpl has no stubs or py.typed; only this module touches it, behind typed signatures
# pyright: reportMissingTypeStubs=false, reportUnknownVariableType=false
# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false

import io
import zipfile
from collections.abc import Mapping
from typing import Any

from docxtpl import DocxTemplate
from jinja2 import Environment, TemplateError
from lxml.etree import LxmlError

# What docxtpl raises for unusable input: not a zip, a package part missing (KeyError),
# malformed XML (lxml) and Jinja syntax, sandbox or undefined-variable errors.
INVALID_DOCX_ERRORS: tuple[type[Exception], ...] = (
    zipfile.BadZipFile,
    KeyError,
    LxmlError,
    TemplateError,
)


def undeclared_variables(docx: bytes, environment: Environment) -> set[str]:
    """Top-level variables a DOCX template reads, parsed with the given Jinja environment."""
    template = DocxTemplate(io.BytesIO(docx))
    return set(template.get_undeclared_template_variables(jinja_env=environment))


def render_with(docx: bytes, variables: Mapping[str, Any], environment: Environment) -> bytes:
    """Fill a DOCX template with the variables (XML-escaped) and return the new DOCX bytes."""
    template = DocxTemplate(io.BytesIO(docx))
    template.render(dict(variables), jinja_env=environment, autoescape=True)
    output = io.BytesIO()
    template.save(output)
    return output.getvalue()
