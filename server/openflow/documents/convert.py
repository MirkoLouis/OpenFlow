"""Headless LibreOffice conversion of a DOCX to PDF, bounded in time and concurrency."""

import asyncio
import contextlib
import os
import signal
import tempfile
from pathlib import Path

import structlog

from openflow.core import error_catalog
from openflow.core.errors import AppError
from openflow.documents.config import DocumentSettings

logger = structlog.get_logger(__name__)

# soffice's stderr is logged only, cut to this many characters.
STDERR_LOG_LIMIT = 2000


def libreoffice_failed(reason: str, exit_code: int | None = None) -> AppError:
    """The retryable converter error; details carry the reason only, never soffice output."""
    return AppError(
        error_catalog.DEPENDENCY_LIBREOFFICE_FAILED,
        "The document converter failed",
        {"reason": reason, "exit_code": exit_code},
    )


async def kill_process_group(process: asyncio.subprocess.Process) -> None:
    """SIGKILL the whole process group (soffice spawns children) and reap the process."""
    # The group may already be gone; that is the goal.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    await process.wait()


class Converter:
    """Runs soffice per conversion, at most `libreoffice_max_concurrent` at a time."""

    def __init__(self, settings: DocumentSettings) -> None:
        self._settings = settings
        self._semaphore = asyncio.Semaphore(settings.libreoffice_max_concurrent)

    async def to_pdf(self, docx: bytes) -> bytes:
        """Convert DOCX bytes to PDF bytes inside a private temp directory and profile."""
        async with self._semaphore:
            with tempfile.TemporaryDirectory(prefix="openflow-soffice-") as work_dir:
                return await self._convert(Path(work_dir), docx)

    async def _convert(self, work_dir: Path, docx: bytes) -> bytes:
        """Write the input, run soffice and read the produced PDF."""
        profile_dir = work_dir / "profile"
        out_dir = work_dir / "out"
        docx_path = work_dir / "in.docx"
        profile_dir.mkdir()
        out_dir.mkdir()
        docx_path.write_bytes(docx)
        await self._run_soffice(profile_dir, out_dir, docx_path)
        pdf_path = out_dir / "in.pdf"
        # Exit 0 without a PDF is a failure too.
        if not pdf_path.is_file():
            raise libreoffice_failed("no_output", 0)
        return pdf_path.read_bytes()

    async def _run_soffice(self, profile_dir: Path, out_dir: Path, docx_path: Path) -> None:
        """Run the converter in its own session; kill the group on timeout or cancellation."""
        try:
            process = await asyncio.create_subprocess_exec(
                self._settings.soffice_path,
                f"-env:UserInstallation=file://{profile_dir}",
                "--headless",
                "--norestore",
                "--convert-to",
                "pdf",
                "--outdir",
                str(out_dir),
                str(docx_path),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except OSError:
            # Binary missing or not executable.
            raise libreoffice_failed("not_found") from None
        try:
            _, stderr = await asyncio.wait_for(
                process.communicate(), self._settings.libreoffice_timeout_seconds
            )
        except TimeoutError:
            await kill_process_group(process)
            raise libreoffice_failed("timeout") from None
        finally:
            # Cancellation or an unexpected error must not leave soffice running.
            if process.returncode is None:
                await kill_process_group(process)
        if process.returncode != 0:
            logger.warning(
                "libreoffice_failed",
                exit_code=process.returncode,
                stderr=stderr.decode("utf-8", "replace")[:STDERR_LOG_LIMIT],
            )
            raise libreoffice_failed("exit_code", process.returncode)
