"""Seed pipelines shipped with the package: load and validate them with the engine. No DB I/O."""

import json
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jinja2 import TemplateSyntaxError
from jinja2.sandbox import SandboxedEnvironment
from pydantic import ValidationError

from openflow.engine.definition import (
    GenerateDocumentAction,
    PipelineDefinition,
    SendEmailAction,
    StrictModel,
)
from openflow.engine.docx_template import undeclared_variables
from openflow.engine.forms import FormDefinitionDoc, check_form_definition
from openflow.engine.validate import validate_definition

# Seeds live inside the package so they ship with the wheel and the container image
DEFAULT_SEEDS_DIR = Path(__file__).resolve().parent.parent / "seeds"


class SeedError(Exception):
    """Raised when any seed is malformed; `problems` lists every one, prefixed by seed slug."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("Invalid seed pipelines:\n" + "\n".join(problems))
        self.problems = problems


class SeedFile(StrictModel):
    """Shape of a seed's pipeline.json."""

    slug: str
    name: str
    definition: PipelineDefinition


@dataclass(frozen=True)
class SeedEmail:
    """A seed email template: Jinja sources for the subject, HTML body and text body."""

    key: str
    subject: str
    html: str
    text: str


@dataclass(frozen=True)
class SeedDocument:
    """A seed document template: the raw DOCX bytes of a docxtpl template."""

    key: str
    docx: bytes


@dataclass(frozen=True)
class SeedPipeline:
    """A validated seed: the pipeline definition plus its forms keyed by form key."""

    slug: str
    name: str
    definition: PipelineDefinition
    forms: dict[str, FormDefinitionDoc]
    emails: dict[str, SeedEmail]
    documents: dict[str, SeedDocument]


def _default_role_keys() -> set[str]:
    """Preset role keys; imported lazily to avoid an engine -> services import cycle."""
    from openflow.services.roles import PRESET_ROLES

    return set(PRESET_ROLES)


def _read_json(path: Path, base: Path) -> Any:
    """Read a JSON file that must resolve inside `base` (blocks symlink escapes)."""
    resolved = path.resolve()
    if not resolved.is_relative_to(base):
        raise ValueError(f"{path.name} resolves outside the seeds directory")
    return json.loads(resolved.read_text(encoding="utf-8"))


def _load_forms(
    seed_dir: Path, base: Path, slug: str, problems: list[str]
) -> dict[str, FormDefinitionDoc]:
    """Parse every forms/*.json; the form key must match the file stem."""
    forms: dict[str, FormDefinitionDoc] = {}
    for path in sorted((seed_dir / "forms").glob("*.json")):
        # Parse errors become problems instead of aborting the other seeds
        try:
            doc = FormDefinitionDoc.model_validate(_read_json(path, base))
        except (OSError, ValueError, ValidationError) as error:
            problems.append(f"{slug}: form file {path.name}: {_first_line(error)}")
            continue
        if doc.key != path.stem:
            problems.append(f"{slug}: form file {path.name} has key '{doc.key}'")
            continue
        problems.extend(f"{slug}: form '{doc.key}': {p}" for p in check_form_definition(doc))
        forms[doc.key] = doc
    return forms


def _first_line(error: Exception) -> str:
    """Compact one-line text for a parse error."""
    return " ".join(str(error).split())


# Files making up one email template, as (SeedEmail field, file suffix)
EMAIL_PARTS = (("subject", "subject.txt"), ("html", "html.j2"), ("text", "txt.j2"))


def _email_template_keys(definition: PipelineDefinition) -> list[str]:
    """Template keys referenced by send_email on_enter actions, in first-use order."""
    keys: dict[str, None] = {}
    # Collect each referenced template once
    for stage in definition.stages:
        for action in stage.on_enter:
            if isinstance(action, SendEmailAction):
                keys[action.template] = None
    return list(keys)


def _read_email_part(emails_dir: Path, base: Path, key: str, suffix: str) -> str | None:
    """Read one template file when it exists inside `base`; None when missing or escaping."""
    resolved = (emails_dir / f"{key}.{suffix}").resolve()
    if not resolved.is_relative_to(base) or not resolved.is_file():
        return None
    return resolved.read_text(encoding="utf-8")


def _load_emails(
    seed_dir: Path, base: Path, definition: PipelineDefinition, problems: list[str]
) -> dict[str, SeedEmail]:
    """Load every template a send_email action names; check files exist and parse as Jinja."""
    emails: dict[str, SeedEmail] = {}
    environment = SandboxedEnvironment()
    slug = seed_dir.name
    for key in _email_template_keys(definition):
        parts: dict[str, str] = {}
        # Every template needs all three files
        for field, suffix in EMAIL_PARTS:
            try:
                source = _read_email_part(seed_dir / "emails", base, key, suffix)
            except (OSError, ValueError) as error:
                problems.append(f"{slug}: email template '{key}' {suffix}: {_first_line(error)}")
                continue
            if source is None:
                problems.append(f"{slug}: send_email template '{key}' is missing {suffix}")
                continue
            # A syntax error would otherwise only surface when the job runs
            try:
                environment.parse(source)
            except TemplateSyntaxError as error:
                problems.append(f"{slug}: email template '{key}' {suffix}: {_first_line(error)}")
                continue
            parts[field] = source
        # Only fully valid templates are kept
        if len(parts) == len(EMAIL_PARTS):
            emails[key] = SeedEmail(key=key, **{**parts, "subject": parts["subject"].strip()})
    return emails


# Variables the document renderer supplies to every DOCX template
DOCUMENT_VARIABLES = frozenset({"candidate", "job", "org", "stage", "application", "issued_on"})


def _document_template_keys(definition: PipelineDefinition) -> list[str]:
    """Template keys referenced by generate_document on_enter actions, in first-use order."""
    keys: dict[str, None] = {}
    # Collect each referenced template once
    for stage in definition.stages:
        for action in stage.on_enter:
            if isinstance(action, GenerateDocumentAction):
                keys[action.template] = None
    return list(keys)


def _read_document_file(documents_dir: Path, base: Path, key: str) -> bytes | None:
    """Read one DOCX when it exists inside `base`; None when missing or escaping."""
    resolved = (documents_dir / f"{key}.docx").resolve()
    if not resolved.is_relative_to(base) or not resolved.is_file():
        return None
    return resolved.read_bytes()


def _document_problem(key: str, docx: bytes) -> str | None:
    """Describe why a DOCX template is unusable, or None when it parses with known variables."""
    # A syntax error or a corrupt package would otherwise only surface when the job runs
    try:
        variables = undeclared_variables(docx, SandboxedEnvironment())
    except (TemplateSyntaxError, zipfile.BadZipFile, KeyError, ValueError, OSError) as error:
        return f"document template '{key}': {_first_line(error)}"
    unknown = sorted(variables - DOCUMENT_VARIABLES)
    if unknown:
        return f"document template '{key}' uses unknown variable(s): {', '.join(unknown)}"
    return None


def _load_documents(
    seed_dir: Path, base: Path, definition: PipelineDefinition, problems: list[str]
) -> dict[str, SeedDocument]:
    """Load every DOCX a generate_document action names; check it exists and parses."""
    documents: dict[str, SeedDocument] = {}
    slug = seed_dir.name
    for key in _document_template_keys(definition):
        try:
            docx = _read_document_file(seed_dir / "documents", base, key)
        except OSError as error:
            problems.append(f"{slug}: document template '{key}': {_first_line(error)}")
            continue
        if docx is None:
            problems.append(f"{slug}: generate_document template '{key}' is missing")
            continue
        problem = _document_problem(key, docx)
        # Only fully valid templates are kept
        if problem is not None:
            problems.append(f"{slug}: {problem}")
            continue
        documents[key] = SeedDocument(key=key, docx=docx)
    return documents


def _load_seed(
    seed_dir: Path, base: Path, role_keys: set[str], problems: list[str]
) -> SeedPipeline | None:
    """Load one seed directory; appends problems and returns None when it can't be parsed."""
    slug = seed_dir.name
    try:
        seed_file = SeedFile.model_validate(_read_json(seed_dir / "pipeline.json", base))
    except (OSError, ValueError, ValidationError) as error:
        problems.append(f"{slug}: pipeline.json: {_first_line(error)}")
        return None
    if seed_file.slug != slug:
        problems.append(
            f"{slug}: pipeline.json slug '{seed_file.slug}' differs from the directory name"
        )
    forms = _load_forms(seed_dir, base, slug, problems)
    emails = _load_emails(seed_dir, base, seed_file.definition, problems)
    documents = _load_documents(seed_dir, base, seed_file.definition, problems)
    problems.extend(
        f"{slug}: {p}" for p in validate_definition(seed_file.definition, set(forms), role_keys)
    )
    return SeedPipeline(
        slug=slug,
        name=seed_file.name,
        definition=seed_file.definition,
        forms=forms,
        emails=emails,
        documents=documents,
    )


def load_seed_pipelines(
    seeds_dir: Path = DEFAULT_SEEDS_DIR, role_keys: set[str] | None = None
) -> list[SeedPipeline]:
    """Load and validate every seed; raise one SeedError listing all problems."""
    base = seeds_dir.resolve()
    # A missing seeds directory is a seed problem, not a raw OSError
    if not base.is_dir():
        raise SeedError([f"seeds directory not found: {seeds_dir}"])
    roles = role_keys if role_keys is not None else _default_role_keys()
    problems: list[str] = []
    seeds: list[SeedPipeline] = []
    # Each subdirectory is one seed
    seed_dirs = sorted(p for p in base.iterdir() if p.is_dir() and p.name != "__pycache__")
    # An empty directory would silently seed nothing
    if not seed_dirs:
        raise SeedError([f"no seed pipelines found in {seeds_dir}"])
    for seed_dir in seed_dirs:
        seed = _load_seed(seed_dir, base, roles, problems)
        # Unparseable seeds already recorded their problem
        if seed is not None:
            seeds.append(seed)
    if problems:
        raise SeedError(problems)
    return seeds
