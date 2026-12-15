"""LibreOffice conversion: the real binary, and stubs for failure modes."""

import asyncio
import shutil
import time
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import pytest

from openflow.actions.context import TemplateContext
from openflow.core import error_catalog
from openflow.core.errors import AppError
from openflow.documents.config import (
    DocumentSettings,
    load_document_settings,
)
from openflow.documents.convert import Converter
from openflow.documents.render import render_docx
from openflow.engine.seeds import load_seed_pipelines
from tests.documents.stub_soffice import write_stub

CONTEXT = TemplateContext(
    candidate_full_name="Ada Lovelace",
    candidate_email=None,
    job_title="Teacher I",
    job_department="Mathematics",
    org_name="Acme School",
    stage_name="Appointment",
    application_id=UUID("00000000-0000-7000-8000-000000000001"),
    pipeline_version_id=UUID("00000000-0000-7000-8000-000000000002"),
    job_id=UUID("00000000-0000-7000-8000-000000000003"),
)


def settings_for(tmp_path: Path, soffice_path: str, timeout: float = 120) -> DocumentSettings:
    """Settings pointing at a given soffice binary or stub."""
    return DocumentSettings(
        file_storage_dir=tmp_path / "files",
        soffice_path=soffice_path,
        libreoffice_timeout_seconds=timeout,
    )


def real_soffice() -> str:
    """The soffice on PATH; a missing binary fails the test (never skips it)."""
    found = shutil.which("soffice")
    assert found is not None, "soffice is not on PATH: run inside `nix develop`"
    return found


def seed_docx() -> bytes:
    """The shipped appointment paper, rendered with sample values."""
    seed = next(seed for seed in load_seed_pipelines() if seed.slug == "deped_teacher_1")
    return render_docx(seed.documents["appointment_paper"].docx, CONTEXT, date(2026, 12, 11))


async def test_converts_seed_template_to_pdf(tmp_path: Path) -> None:
    """The real soffice turns the rendered seed template into a PDF."""
    converter = Converter(settings_for(tmp_path, real_soffice()))
    pdf = await converter.to_pdf(seed_docx())
    assert pdf.startswith(b"%PDF-")


async def test_concurrent_conversions_use_separate_profiles(tmp_path: Path) -> None:
    """Two simultaneous conversions both succeed (a shared profile would lock)."""
    converter = Converter(settings_for(tmp_path, real_soffice()))
    docx = seed_docx()
    first, second = await asyncio.gather(converter.to_pdf(docx), converter.to_pdf(docx))
    assert first.startswith(b"%PDF-")
    assert second.startswith(b"%PDF-")


def process_is_gone(pid: int) -> bool:
    """True when the pid no longer exists or is only a zombie awaiting reaping."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return True
    # The state letter follows the parenthesised command name.
    return stat.rsplit(")", 1)[1].split()[0] == "Z"


async def wait_until_gone(pid: int) -> None:
    """Poll briefly for a pid to disappear (the kill is asynchronous)."""
    for _ in range(40):
        if process_is_gone(pid):
            return
        await asyncio.sleep(0.05)


async def test_timeout_kills_process_group(tmp_path: Path) -> None:
    """A hung soffice is killed with its children and reported as a timeout."""
    stub = write_stub(tmp_path, "hang")
    converter = Converter(settings_for(tmp_path, str(stub), timeout=1))
    started = time.monotonic()
    with pytest.raises(AppError) as raised:
        await converter.to_pdf(b"docx")
    assert raised.value.spec is error_catalog.DEPENDENCY_LIBREOFFICE_FAILED
    assert raised.value.details == {"reason": "timeout", "exit_code": None}
    assert time.monotonic() - started < 30
    # The stub's background child (not just the shell) must be dead.
    child_pid = int((tmp_path / "child.pid").read_text())
    await wait_until_gone(child_pid)
    assert process_is_gone(child_pid)


async def test_nonzero_exit_reaps_lingering_child(tmp_path: Path) -> None:
    """A soffice that exits 1 but leaves a background child leaves no survivor."""
    stub = write_stub(tmp_path, "crash_with_child")
    converter = Converter(settings_for(tmp_path, str(stub)))
    with pytest.raises(AppError) as raised:
        await converter.to_pdf(b"docx")
    assert raised.value.details == {"reason": "exit_code", "exit_code": 1}
    child_pid = int((tmp_path / "child.pid").read_text())
    await wait_until_gone(child_pid)
    assert process_is_gone(child_pid)


async def test_hostile_name_template_converts_to_pdf(tmp_path: Path) -> None:
    """Markup and template syntax in the candidate name still yield a real PDF."""
    hostile = replace(CONTEXT, candidate_full_name="Ana <b>&amp; {{ 7*7 }}")
    seed = next(seed for seed in load_seed_pipelines() if seed.slug == "deped_teacher_1")
    docx = render_docx(seed.documents["appointment_paper"].docx, hostile, date(2026, 12, 11))
    converter = Converter(settings_for(tmp_path, real_soffice()))
    pdf = await converter.to_pdf(docx)
    assert pdf.startswith(b"%PDF-")


async def test_crash_and_no_output_are_retryable_dependency_errors(tmp_path: Path) -> None:
    """A non-zero exit and an exit 0 without a PDF are both libreoffice_failed."""
    expected = {
        "crash": {"reason": "exit_code", "exit_code": 1},
        "no_output": {"reason": "no_output", "exit_code": 0},
    }
    for mode, details in expected.items():
        converter = Converter(settings_for(tmp_path, str(write_stub(tmp_path, mode))))
        with pytest.raises(AppError) as raised:
            await converter.to_pdf(b"docx")
        assert raised.value.spec is error_catalog.DEPENDENCY_LIBREOFFICE_FAILED, mode
        assert raised.value.retryable is True, mode
        assert raised.value.details == details, mode


async def test_missing_binary_is_libreoffice_failed(tmp_path: Path) -> None:
    """SOFFICE_PATH pointing nowhere is a not_found converter failure."""
    settings = load_document_settings(
        {"FILE_STORAGE_DIR": str(tmp_path / "files"), "SOFFICE_PATH": "/nonexistent/soffice"}
    )
    with pytest.raises(AppError) as raised:
        await Converter(settings).to_pdf(b"docx")
    assert raised.value.spec is error_catalog.DEPENDENCY_LIBREOFFICE_FAILED
    assert raised.value.details == {"reason": "not_found", "exit_code": None}


def test_settings_missing_storage_dir_is_config_error() -> None:
    """A missing FILE_STORAGE_DIR (or a bad timeout) is config.missing_setting."""
    with pytest.raises(AppError) as raised:
        load_document_settings({})
    assert raised.value.spec is error_catalog.CONFIG_MISSING_SETTING
    assert cast(dict[str, Any], raised.value.details)["settings"] == ["FILE_STORAGE_DIR"]
    with pytest.raises(AppError) as bad:
        load_document_settings({"FILE_STORAGE_DIR": "/x", "LIBREOFFICE_TIMEOUT_SECONDS": "0"})
    assert bad.value.spec is error_catalog.CONFIG_MISSING_SETTING


def test_settings_create_the_storage_dir(tmp_path: Path) -> None:
    """A missing storage dir is created at load; an uncreatable one is a config error."""
    target = tmp_path / "new" / "files"
    load_document_settings({"FILE_STORAGE_DIR": str(target)})
    assert target.is_dir()
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a directory")
    with pytest.raises(AppError) as raised:
        load_document_settings({"FILE_STORAGE_DIR": str(blocker / "files")})
    assert raised.value.spec is error_catalog.CONFIG_MISSING_SETTING


def test_settings_defaults_and_resolution(tmp_path: Path) -> None:
    """Defaults apply and the storage dir is made absolute."""
    settings = load_document_settings({"FILE_STORAGE_DIR": str(tmp_path / "a" / ".." / "b")})
    assert settings.file_storage_dir == tmp_path / "b"
    assert settings.soffice_path == "soffice"
    assert settings.libreoffice_timeout_seconds == 60
    assert settings.libreoffice_max_concurrent == 2
