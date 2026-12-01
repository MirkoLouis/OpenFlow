"""Seed pipelines shipped with the package: load and validate them with the engine. No DB I/O."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from openflow.engine.definition import PipelineDefinition, StrictModel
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
class SeedPipeline:
    """A validated seed: the pipeline definition plus its forms keyed by form key."""

    slug: str
    name: str
    definition: PipelineDefinition
    forms: dict[str, FormDefinitionDoc]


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
    problems.extend(
        f"{slug}: {p}" for p in validate_definition(seed_file.definition, set(forms), role_keys)
    )
    return SeedPipeline(
        slug=slug, name=seed_file.name, definition=seed_file.definition, forms=forms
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
