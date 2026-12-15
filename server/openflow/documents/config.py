"""Document settings (storage directory, LibreOffice), read from the environment only."""

import os
from collections.abc import Mapping
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from openflow.core import error_catalog
from openflow.core.errors import AppError


class DocumentSettings(BaseModel):
    """Where PDFs are stored and how soffice is run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    file_storage_dir: Path
    soffice_path: str = Field(default="soffice", min_length=1)
    libreoffice_timeout_seconds: float = Field(default=60, gt=0)
    libreoffice_max_concurrent: int = Field(default=2, ge=1)


def load_document_settings(env: Mapping[str, str] | None = None) -> DocumentSettings:
    """Build settings from the environment; a missing or invalid value is a config error."""
    source = os.environ if env is None else env
    values: dict[str, str] = {}
    # Pick this class's variables only; an empty value counts as unset.
    for name in DocumentSettings.model_fields:
        raw = source.get(name.upper())
        if raw:
            values[name] = raw
    try:
        settings = DocumentSettings.model_validate(values)
    except ValidationError as error:
        # Name the variables only: input values are never echoed.
        names = sorted({str(problem["loc"][0]).upper() for problem in error.errors()})
        message = f"Missing or invalid document settings: {', '.join(names)}"
        raise AppError(error_catalog.CONFIG_MISSING_SETTING, message, {"settings": names}) from None
    # A relative storage dir would depend on the working directory.
    resolved = settings.file_storage_dir.resolve()
    # Fail fast at startup when the directory cannot be created.
    try:
        resolved.mkdir(parents=True, exist_ok=True)
    except OSError:
        message = "Missing or invalid document settings: FILE_STORAGE_DIR"
        raise AppError(
            error_catalog.CONFIG_MISSING_SETTING, message, {"settings": ["FILE_STORAGE_DIR"]}
        ) from None
    return settings.model_copy(update={"file_storage_dir": resolved})
