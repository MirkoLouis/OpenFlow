"""Document API: list an application's documents and download a PDF, scope and org checked."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.config import Settings
from openflow.core.db import session_factory_for, set_org_context
from openflow.models.document import Document
from openflow.repositories import documents as documents_repository
from tests.conftest import LoginAs, SeededJobs, seed_application

PDF_BYTES = b"%PDF-1.4\n% test document\n"
DIGEST = "a" * 64
SENTINEL = b"SENTINEL-OUTSIDE-BASE"

INSERT_DOCUMENT_SQL = text(
    "INSERT INTO documents (id, org_id, application_id, template_key, storage_path, media_type, "
    "size, sha256, created_by_job_id, created_at) "
    "VALUES (:id, :org, :application, 'appointment_paper', :path, 'application/pdf', :size, :sha, "
    ":job, :created_at)"
)
INSERT_JOB_SQL = text(
    "INSERT INTO background_jobs (org_id, kind, idempotency_key, application_id) "
    "VALUES (:org, 'generate_document', :key, :application) RETURNING id"
)


def error_code(response: httpx.Response) -> str:
    """The error envelope's code."""
    return response.json()["error"]["code"]


async def seed_document(
    owner_engine: AsyncEngine,
    jobs: SeededJobs,
    application_id: UUID,
    base: Path,
    *,
    created_at: datetime | None = None,
    write_file: bool = True,
) -> UUID:
    """Insert a document row (and its PDF below the base unless write_file is False)."""
    document_id = uuid4()
    relative = f"{jobs.org_id}/{application_id}/{document_id}.pdf"
    # Store the file where the row points, like the worker does.
    if write_file:
        target = base / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(PDF_BYTES)
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, jobs.org_id)
        job_id = (
            await session.execute(
                INSERT_JOB_SQL,
                {"org": jobs.org_id, "key": str(document_id), "application": application_id},
            )
        ).scalar_one()
        await session.execute(
            INSERT_DOCUMENT_SQL,
            {
                "id": document_id,
                "org": jobs.org_id,
                "application": application_id,
                "path": relative,
                "size": len(PDF_BYTES),
                "sha": DIGEST,
                "job": job_id,
                "created_at": created_at or datetime.now(UTC),
            },
        )
    return document_id


@pytest.fixture
def storage_base(test_settings: Settings) -> Path:
    """The configured storage directory the app reads from."""
    return test_settings.file_storage_dir


async def test_list_documents_newest_first(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine, storage_base: Path
) -> None:
    """The list is newest first and never exposes storage_path or sha256."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    now = datetime.now(UTC)
    older = await seed_document(
        owner_engine, jobs_a, application_id, storage_base, created_at=now - timedelta(hours=1)
    )
    newer = await seed_document(owner_engine, jobs_a, application_id, storage_base, created_at=now)
    client = await login_as("hr_admin")
    response = await client.get(f"/api/applications/{application_id}/documents")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["id"] for item in body] == [str(newer), str(older)]
    first = body[0]
    assert first["application_id"] == str(application_id)
    assert first["template_key"] == "appointment_paper"
    assert first["media_type"] == "application/pdf"
    assert first["size"] == len(PDF_BYTES)
    assert first["download_url"] == f"/api/documents/{newer}/download"
    assert first["preview_url"] == first["download_url"]
    assert "storage_path" not in first
    assert "sha256" not in first


async def test_download_streams_pdf_with_attachment_headers(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine, storage_base: Path
) -> None:
    """The PDF bytes stream with attachment, nosniff and pdf media type headers."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    document_id = await seed_document(owner_engine, jobs_a, application_id, storage_base)
    client = await login_as("hr_admin")
    response = await client.get(f"/api/documents/{document_id}/download")
    assert response.status_code == 200, response.text
    assert response.content == PDF_BYTES
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="appointment_paper-{application_id}.pdf"'
    )


async def test_download_respects_scope_and_org(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    jobs_b: SeededJobs,
    owner_engine: AsyncEngine,
    storage_base: Path,
) -> None:
    """Out of scope is 403, another org is 404, a role without document.view is 403."""
    tech_application, _ = await seed_application(owner_engine, jobs_a, "applied", tech=True)
    tech_document = await seed_document(owner_engine, jobs_a, tech_application, storage_base)
    deped_application, _ = await seed_application(owner_engine, jobs_a, "applied")
    deped_document = await seed_document(owner_engine, jobs_a, deped_application, storage_base)
    # A hiring manager (assigned scope) is on the DepEd job only.
    manager = await login_as("hiring_manager")
    refused = await manager.get(f"/api/documents/{tech_document}/download")
    assert (refused.status_code, error_code(refused)) == (403, "authz.out_of_scope")
    assert PDF_BYTES not in refused.content
    allowed = await manager.get(f"/api/documents/{deped_document}/download")
    assert allowed.status_code == 200
    # The list endpoint applies the same scope.
    listed = await manager.get(f"/api/applications/{tech_application}/documents")
    assert (listed.status_code, error_code(listed)) == (403, "authz.out_of_scope")
    # Org B's owner cannot see org A's document: RLS makes it not found.
    other_org = await login_as("owner", org="b")
    hidden = await other_org.get(f"/api/documents/{deped_document}/download")
    assert (hidden.status_code, error_code(hidden)) == (404, "resource.not_found")
    assert PDF_BYTES not in hidden.content
    # An evaluator holds no document.view: require() refuses before any lookup.
    evaluator = await login_as("evaluator")
    forbidden = await evaluator.get(f"/api/documents/{deped_document}/download")
    assert (forbidden.status_code, error_code(forbidden)) == (403, "authz.missing_permission")
    assert PDF_BYTES not in forbidden.content


async def test_download_refuses_path_outside_base(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    owner_engine: AsyncEngine,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A row whose path escapes the base is file_missing and never streams the file."""
    base = tmp_path / "a" / "b" / "files"
    base.mkdir(parents=True)
    monkeypatch.setattr(test_settings, "file_storage_dir", base)
    # base/../../etc/passwd resolves below tmp_path/a, outside the base.
    sentinel = tmp_path / "a" / "etc" / "passwd"
    sentinel.parent.mkdir(parents=True)
    sentinel.write_bytes(SENTINEL)
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    document_id = await seed_document(owner_engine, jobs_a, application_id, base)
    # A transient row (never added to a session) with a traversal path.
    escaping = Document(
        id=document_id,
        org_id=jobs_a.org_id,
        application_id=application_id,
        template_key="appointment_paper",
        storage_path="../../etc/passwd",
        media_type="application/pdf",
        size=len(PDF_BYTES),
        sha256=DIGEST,
        created_by_job_id=uuid4(),
        created_at=datetime.now(UTC),
    )

    async def escaping_row(_session: object, _document_id: UUID) -> Document:
        """Return the transient row (the table CHECK normally prevents such a path)."""
        return escaping

    monkeypatch.setattr(documents_repository, "get_document", escaping_row)
    client = await login_as("hr_admin")
    response = await client.get(f"/api/documents/{document_id}/download")
    assert (response.status_code, error_code(response)) == (500, "document.file_missing")
    assert SENTINEL not in response.content


async def test_download_missing_file_is_file_missing(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine, storage_base: Path
) -> None:
    """A row without its file on disk is a 500 document.file_missing."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    document_id = await seed_document(
        owner_engine, jobs_a, application_id, storage_base, write_file=False
    )
    client = await login_as("hr_admin")
    response = await client.get(f"/api/documents/{document_id}/download")
    assert (response.status_code, error_code(response)) == (500, "document.file_missing")
