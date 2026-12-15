"""The generate_document job handler: one stored PDF per job, retries, dead letters, CLI wiring."""

import hashlib
import random
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core import error_catalog
from openflow.core.db import session_factory_for
from openflow.core.errors import AppError
from openflow.documents.config import DocumentSettings
from openflow.documents.convert import Converter
from openflow.repositories import documents as documents_repository
from openflow.worker.handlers import build_handlers
from openflow.worker.runner import Worker, WorkerConfig
from tests.conftest import LoginAs, SeededJobs, seed_application
from tests.documents.stub_soffice import write_stub
from tests.test_outbox import jobs_of, post_move
from tests.worker.process_helpers import SERVER_DIR, worker_environment
from tests.worker.test_runner import attempts_of, job_row, owner_sql


def settings_for(storage: Path, soffice_path: str, timeout: float = 120) -> DocumentSettings:
    """Document settings for a storage directory and a soffice binary (or stub)."""
    return DocumentSettings(
        file_storage_dir=storage, soffice_path=soffice_path, libreoffice_timeout_seconds=timeout
    )


def make_worker(app_engine: AsyncEngine, handlers: Any) -> Worker:
    """A worker on the app role with a seeded rng."""
    config = WorkerConfig(worker_id="document-worker", lease=timedelta(seconds=60))
    return Worker(session_factory_for(app_engine), config, handlers=handlers, rng=random.Random(5))


def real_converter(storage: Path) -> Converter:
    """A converter on the real soffice found on PATH."""
    return Converter(settings_for(storage, "soffice"))


async def move_to_appointment(
    login_as: LoginAs, jobs: SeededJobs, owner_engine: AsyncEngine
) -> tuple[UUID, UUID]:
    """Move a fresh DepEd application from ranking into appointment; return (application, job)."""
    application_id, _ = await seed_application(owner_engine, jobs, "ranking")
    client = await login_as("hr_admin")
    response = await post_move(client, application_id, "appointment")
    assert response.status_code == 200, response.text
    (job,) = await jobs_of(owner_engine, jobs.org_id, application_id)
    assert job.kind == "generate_document"
    return application_id, job.id


async def documents_of(owner_engine: AsyncEngine, org_id: UUID, application_id: UUID) -> list[Any]:
    """The application's documents rows."""
    return await owner_sql(
        owner_engine,
        org_id,
        "SELECT * FROM documents WHERE application_id = :a",
        a=application_id,
    )


async def drain_until_settled(
    worker: Worker, owner_engine: AsyncEngine, org_id: UUID, job_id: UUID, rounds: int
) -> None:
    """Drain `rounds` times, forcing a requeued job due before each next attempt."""
    for _ in range(rounds):
        await worker.drain()
        await owner_sql(
            owner_engine,
            org_id,
            "UPDATE background_jobs SET run_at = now() - interval '1 second' "
            "WHERE id = :j AND status = 'queued'",
            j=job_id,
        )


async def test_deped_move_to_appointment_produces_one_pdf(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """The move queues the job; one drain stores one PDF, records it and audits it."""
    application_id, job_id = await move_to_appointment(login_as, jobs_a, owner_engine)
    handlers = build_handlers(None, real_converter(tmp_path), tmp_path)
    worker = make_worker(app_engine, handlers)
    assert await worker.drain() == 1
    job = await job_row(owner_engine, jobs_a.org_id, job_id)
    assert job.status == "succeeded"
    (document,) = await documents_of(owner_engine, jobs_a.org_id, application_id)
    assert document.media_type == "application/pdf"
    assert document.template_key == "appointment_paper"
    assert document.created_by_job_id == job_id
    assert document.storage_path == f"{jobs_a.org_id}/{application_id}/{document.id}.pdf"
    data = (tmp_path / document.storage_path).read_bytes()
    assert data.startswith(b"%PDF-")
    assert document.size == len(data)
    assert document.sha256 == hashlib.sha256(data).hexdigest()
    audit = await owner_sql(
        owner_engine,
        jobs_a.org_id,
        "SELECT * FROM audit_log WHERE action = 'document.generated' AND entity_id = :a",
        a=application_id,
    )
    assert len(audit) == 1
    assert audit[0].actor_id is None
    assert audit[0].data == {
        "job_id": str(job_id),
        "document_id": str(document.id),
        "template": "appointment_paper",
        "sha256": document.sha256,
    }


async def test_libreoffice_timeout_retries_then_dead_letters(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """A hung soffice times out on every attempt; the job dead-letters without a document."""
    application_id, job_id = await move_to_appointment(login_as, jobs_a, owner_engine)
    await owner_sql(
        owner_engine,
        jobs_a.org_id,
        "UPDATE background_jobs SET max_attempts = 3 WHERE id = :j",
        j=job_id,
    )
    stub = write_stub(tmp_path, "hang")
    converter = Converter(settings_for(tmp_path / "files", str(stub), timeout=1))
    worker = make_worker(app_engine, build_handlers(None, converter, tmp_path / "files"))
    await drain_until_settled(worker, owner_engine, jobs_a.org_id, job_id, rounds=3)
    job = await job_row(owner_engine, jobs_a.org_id, job_id)
    assert job.status == "dead"
    assert job.attempts == 3
    attempts = await attempts_of(owner_engine, jobs_a.org_id, job_id)
    assert [a.outcome for a in attempts] == ["failed"] * 3
    assert {a.error["code"] for a in attempts} == {"dependency.libreoffice_failed"}
    assert await documents_of(owner_engine, jobs_a.org_id, application_id) == []


async def test_failure_after_file_write_retries_to_one_document(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The row insert fails once after the file is written: one row, one orphan file remain."""
    application_id, job_id = await move_to_appointment(login_as, jobs_a, owner_engine)
    real_insert = documents_repository.insert_document
    calls: list[int] = []

    async def insert_failing_once(*args: Any, **kwargs: Any) -> None:
        """Raise a retryable error on the first call, then delegate."""
        calls.append(1)
        if len(calls) == 1:
            raise AppError(error_catalog.DEPENDENCY_FILE_STORAGE_FAILED)
        await real_insert(*args, **kwargs)

    monkeypatch.setattr(documents_repository, "insert_document", insert_failing_once)
    worker = make_worker(app_engine, build_handlers(None, real_converter(tmp_path), tmp_path))
    await drain_until_settled(worker, owner_engine, jobs_a.org_id, job_id, rounds=2)
    job = await job_row(owner_engine, jobs_a.org_id, job_id)
    assert job.status == "succeeded"
    (document,) = await documents_of(owner_engine, jobs_a.org_id, application_id)
    assert (tmp_path / document.storage_path).is_file()
    pdfs = list((tmp_path / str(jobs_a.org_id) / str(application_id)).glob("*.pdf"))
    assert len(pdfs) == 2
    unreferenced = [pdf for pdf in pdfs if pdf.name != f"{document.id}.pdf"]
    assert len(unreferenced) == 1


async def test_missing_template_dead_letters_template_missing(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """A version without its document template dead-letters on the first attempt."""
    application_id, job_id = await move_to_appointment(login_as, jobs_a, owner_engine)
    # Template rows are immutable: lift the guard as the owner for this one delete.
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(jobs_a.org_id)}
        )
        await connection.execute(text("ALTER TABLE message_templates DISABLE TRIGGER USER"))
        await connection.execute(
            text(
                "DELETE FROM message_templates WHERE kind = 'document' AND pipeline_version_id = :v"
            ),
            {"v": jobs_a.deped_version_id},
        )
        await connection.execute(text("ALTER TABLE message_templates ENABLE TRIGGER USER"))
    worker = make_worker(app_engine, build_handlers(None, real_converter(tmp_path), tmp_path))
    await worker.drain()
    job = await job_row(owner_engine, jobs_a.org_id, job_id)
    assert job.status == "dead"
    assert job.last_error["code"] == "document.template_missing"
    assert job.attempts == 1
    assert await documents_of(owner_engine, jobs_a.org_id, application_id) == []


async def test_unhandled_until_wired(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """Without a converter and storage the kind is not handled, so the job stays queued."""
    _, job_id = await move_to_appointment(login_as, jobs_a, owner_engine)
    assert "generate_document" not in build_handlers(None)
    assert "generate_document" not in build_handlers(None, real_converter(tmp_path), None)
    assert "generate_document" in build_handlers(None, real_converter(tmp_path), tmp_path)
    assert await make_worker(app_engine, build_handlers(None)).drain() == 0
    job = await job_row(owner_engine, jobs_a.org_id, job_id)
    assert job.status == "queued"


def test_worker_cli_requires_file_storage_dir() -> None:
    """The worker fails fast without FILE_STORAGE_DIR, naming the config error."""
    env = worker_environment()
    env.pop("FILE_STORAGE_DIR", None)
    result = subprocess.run(  # noqa: S603 - fixed interpreter and arguments
        [sys.executable, "-m", "openflow", "worker", "--once"],
        cwd=SERVER_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert "Error [config.missing_setting]" in result.stderr
    assert "FILE_STORAGE_DIR" in result.stderr
    assert result.returncode == 1
