"""Typed wrapper around docxtpl, which ships without type information."""
# docxtpl has no stubs or py.typed; only this module touches it, behind typed signatures
# pyright: reportMissingTypeStubs=false, reportUnknownVariableType=false
# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false

import io

from docxtpl import DocxTemplate
from jinja2 import Environment


def undeclared_variables(docx: bytes, environment: Environment) -> set[str]:
    """Top-level variables a DOCX template reads, parsed with the given Jinja environment."""
    template = DocxTemplate(io.BytesIO(docx))
    return set(template.get_undeclared_template_variables(jinja_env=environment))
