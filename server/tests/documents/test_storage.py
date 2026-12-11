"""Atomic file storage and path confinement."""

import os
from pathlib import Path

import pytest

from openflow.core import error_catalog
from openflow.core.errors import AppError
from openflow.documents.storage import resolve_inside, write_atomic


def test_resolve_inside_rejects_traversal_and_absolute(tmp_path: Path) -> None:
    """Paths leaving the base (dot-dot, absolute, escaping symlink) are file_missing."""
    base = tmp_path / "files"
    base.mkdir()
    (base / "link").symlink_to(tmp_path)
    bad_paths = ("../outside.pdf", "a/../../outside.pdf", "/etc/passwd", "link/secret.pdf", "", ".")
    for bad in bad_paths:
        with pytest.raises(AppError) as raised:
            resolve_inside(base, bad)
        assert raised.value.spec is error_catalog.DOCUMENT_FILE_MISSING, bad
    # A normal nested path resolves below the base.
    assert resolve_inside(base, "org/app/doc.pdf") == base.resolve() / "org" / "app" / "doc.pdf"


def test_write_atomic_leaves_no_temp_file(tmp_path: Path) -> None:
    """The data lands under the final name and no .tmp sibling remains."""
    write_atomic(tmp_path, "org/app/doc.pdf", b"%PDF-1.7 data")
    target = tmp_path / "org" / "app" / "doc.pdf"
    assert target.read_bytes() == b"%PDF-1.7 data"
    assert sorted(path.name for path in target.parent.iterdir()) == ["doc.pdf"]


def test_write_failure_is_file_storage_failed(tmp_path: Path) -> None:
    """A read-only directory surfaces as the retryable storage error."""
    # Root ignores directory permissions, which would make this test prove nothing.
    assert os.geteuid() != 0
    base = tmp_path / "ro"
    base.mkdir()
    base.chmod(0o500)
    try:
        with pytest.raises(AppError) as raised:
            write_atomic(base, "org/doc.pdf", b"x")
    finally:
        base.chmod(0o700)
    assert raised.value.spec is error_catalog.DEPENDENCY_FILE_STORAGE_FAILED
    assert list(base.iterdir()) == []
