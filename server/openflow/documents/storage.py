"""Atomic PDF storage below the configured base directory."""

import contextlib
import os
from pathlib import Path

from openflow.core import error_catalog
from openflow.core.errors import AppError


def resolve_inside(base: Path, relative: str) -> Path:
    """Resolve `relative` below `base`; a path that leaves `base` is a missing file."""
    root = base.resolve()
    resolved = (root / relative).resolve()
    # Absolute paths, `..` and symlinks that escape the base all end up outside it.
    # The base itself ("" or ".") is not a file either.
    if resolved == root or not resolved.is_relative_to(root):
        raise AppError(error_catalog.DOCUMENT_FILE_MISSING, "Document file not found")
    return resolved


def fsync_directory(directory: Path) -> None:
    """Flush a directory entry (a rename or create) to disk."""
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_file_synced(target: Path, data: bytes) -> None:
    """Write bytes to a new file and fsync it before closing."""
    with target.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def write_atomic(base: Path, relative: str, data: bytes) -> None:
    """Write via a temp file in the target directory, then rename it into place."""
    target = resolve_inside(base, relative)
    temporary = target.with_name(f".{target.name}.tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        write_file_synced(temporary, data)
        os.replace(temporary, target)
        fsync_directory(target.parent)
    except OSError:
        # Leave no half-written temp file behind; the job retries the whole write.
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
        raise AppError(
            error_catalog.DEPENDENCY_FILE_STORAGE_FAILED, "Could not store the document file"
        ) from None
