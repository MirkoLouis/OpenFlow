"""documents table: seed install of templates, append-only grants, FKs, constraints, backfill."""

import base64
import hashlib
import importlib.util
from types import ModuleType
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from openflow.core.db import session_factory_for, set_org_context
from openflow.engine.seeds import load_seed_pipelines
from openflow.repositories import documents as documents_repository
from openflow.repositories import message_templates as templates_repository
from tests.conftest import SERVER_DIR, SeededUser, TwoOrgs, set_context

MIGRATION_PATH = SERVER_DIR / "alembic" / "versions" / "0005_documents.py"
DIGEST = hashlib.sha256(b"pdf").hexdigest()

INSERT_DOCUMENT_SQL = (
    "INSERT INTO documents "
    "(org_id, application_id, template_key, storage_path, media_type, size, sha256, "
    "created_by_job_id) "
    "VALUES (:org, :application, 'appointment_paper', :path, 'application/pdf', 3, :sha256, :job)"
)


def load_migration() -> ModuleType:
    """Import the migration module by file path (its name is not a valid identifier)."""
    spec = importlib.util.spec_from_file_location("migration_0005", MIGRATION_PATH)
    # Fail closed: a missing migration file must not pass silently.
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def document_params(
    org: UUID, application: UUID, job: UUID, path: str = "o/a/d.pdf"
) -> dict[str, object]:
    """Bind values for INSERT_DOCUMENT_SQL."""
    return {"org": org, "application": application, "job": job, "path": path, "sha256": DIGEST}


async def insert_job(connection: AsyncConnection, org: UUID, application: UUID, key: str) -> UUID:
    """Insert one more background job for the org (context already set) and return its id."""
    return (
        await connection.execute(
            text(
                "INSERT INTO background_jobs (org_id, kind, idempotency_key, application_id) "
                "VALUES (:org, 'generate_document', :key, :application) RETURNING id"
            ),
            {"org": org, "key": key, "application": application},
        )
    ).scalar_one()


async def test_seed_install_writes_document_template(
    owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Each seed document becomes one 'document' row whose decoded bytes equal the seed file."""
    seeds = [seed for seed in load_seed_pipelines() if seed.documents]
    assert seeds, "a shipped seed is expected to carry documents"
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_a.org_id)
        # Every seed document must be stored on its own version.
        for seed in seeds:
            version_id = (
                await session.execute(
                    text(
                        "SELECT v.id FROM pipeline_versions AS v "
                        "JOIN pipeline_templates AS t ON t.id = v.template_id "
                        "WHERE t.name = :name"
                    ),
                    {"name": seed.name},
                )
            ).scalar_one()
            for key, document in seed.documents.items():
                template = await templates_repository.get_template(
                    session, version_id, "document", key
                )
                assert template is not None, key
                assert set(template.content) == {"docx_base64"}
                assert base64.b64decode(template.content["docx_base64"]) == document.docx


@pytest.mark.parametrize("statement", ["UPDATE documents SET size = 9", "DELETE FROM documents"])
async def test_documents_are_append_only(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, statement: str
) -> None:
    """The app role holds SELECT and INSERT only, so UPDATE and DELETE are permission errors."""
    await set_context(app_conn, two_orgs.a)
    # The statement text comes from the fixed parameter list above.
    with pytest.raises(DBAPIError, match="permission denied"):
        await app_conn.execute(text(statement))


async def test_cross_org_application_fk_rejected(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """A document of org A cannot point at org B's application (composite FK, RLS-proof)."""
    await set_context(owner_conn, two_orgs.a)
    job = await insert_job(owner_conn, two_orgs.a, two_orgs.engine_a["application"], "fk-app")
    with pytest.raises(IntegrityError, match="documents_org_id_application_id_fkey"):
        await owner_conn.execute(
            text(INSERT_DOCUMENT_SQL),
            document_params(two_orgs.a, two_orgs.engine_b["application"], job),
        )


async def test_cross_org_job_fk_rejected(owner_conn: AsyncConnection, two_orgs: TwoOrgs) -> None:
    """A document of org A cannot point at org B's background job."""
    # A fresh job of org B (the seeded one already has a document, which would trip the UNIQUE).
    await set_context(owner_conn, two_orgs.b)
    job_b = await insert_job(owner_conn, two_orgs.b, two_orgs.engine_b["application"], "fk-job")
    await set_context(owner_conn, two_orgs.a)
    with pytest.raises(IntegrityError, match="documents_org_id_created_by_job_id_fkey"):
        await owner_conn.execute(
            text(INSERT_DOCUMENT_SQL),
            document_params(two_orgs.a, two_orgs.engine_a["application"], job_b),
        )


async def test_one_document_per_job(owner_conn: AsyncConnection, two_orgs: TwoOrgs) -> None:
    """A second document for the same job violates the UNIQUE on created_by_job_id."""
    await set_context(owner_conn, two_orgs.a)
    job = await insert_job(owner_conn, two_orgs.a, two_orgs.engine_a["application"], "one-doc")
    params = document_params(two_orgs.a, two_orgs.engine_a["application"], job)
    await owner_conn.execute(text(INSERT_DOCUMENT_SQL), params)
    with pytest.raises(IntegrityError, match="documents_created_by_job_id_key"):
        await owner_conn.execute(text(INSERT_DOCUMENT_SQL), params)


@pytest.mark.parametrize("path", ["../escape.pdf", "a/../b.pdf", "/abs/file.pdf"])
async def test_storage_path_check_rejects_traversal(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs, path: str
) -> None:
    """Absolute paths and paths containing '..' are rejected by the CHECK constraint."""
    await set_context(owner_conn, two_orgs.a)
    job = await insert_job(owner_conn, two_orgs.a, two_orgs.engine_a["application"], "path-check")
    with pytest.raises(IntegrityError, match="documents_storage_path_check"):
        await owner_conn.execute(
            text(INSERT_DOCUMENT_SQL),
            document_params(two_orgs.a, two_orgs.engine_a["application"], job, path),
        )


async def test_repository_round_trip(
    owner_engine: AsyncEngine, app_engine: AsyncEngine, two_orgs: TwoOrgs
) -> None:
    """insert_document, get_document and list_for_application agree (newest first)."""
    org, application = two_orgs.a, two_orgs.engine_a["application"]
    # Jobs are created by the owner role; the app role only appends documents.
    async with owner_engine.begin() as connection:
        await set_context(connection, org)
        jobs = [await insert_job(connection, org, application, f"repo-{n}") for n in range(2)]
    ids = [UUID(int=(1 << 100) + n) for n in range(2)]
    async with session_factory_for(app_engine)() as session, session.begin():
        await set_org_context(session, org)
        # Insert in order so created_at differs per statement (now() is per transaction).
        for document_id, job_id in zip(ids, jobs, strict=True):
            await documents_repository.insert_document(
                session,
                id=document_id,
                org_id=org,
                application_id=application,
                template_key="appointment_paper",
                storage_path=f"{org}/{application}/{document_id}.pdf",
                media_type="application/pdf",
                size=3,
                sha256=DIGEST,
                created_by_job_id=job_id,
            )
    async with session_factory_for(app_engine)() as session, session.begin():
        await set_org_context(session, org)
        fetched = await documents_repository.get_document(session, ids[0])
        listed = await documents_repository.list_for_application(session, application)
        assert fetched is not None and fetched.id == ids[0] and fetched.sha256 == DIGEST
        # The seeded row of the fixture plus both inserts, all for this application.
        assert {document.id for document in listed} >= set(ids)
        stamps = [document.created_at for document in listed]
        assert stamps == sorted(stamps, reverse=True)
        # Another org's context sees nothing of it.
        await set_org_context(session, two_orgs.b)
        assert await documents_repository.get_document(session, ids[0]) is None


async def test_backfilled_version_document_template(
    owner_conn: AsyncConnection, org_a: SeededUser
) -> None:
    """The frozen backfill restores a missing document template exactly once."""
    migration = load_migration()
    await set_context(owner_conn, org_a.org_id)
    # The frozen constant must equal the committed seed file byte for byte.
    seed_bytes = next(
        document.docx
        for seed in load_seed_pipelines()
        for key, document in seed.documents.items()
        if key == "appointment_paper"
    )
    assert base64.b64decode(migration.APPOINTMENT_PAPER_DOCX_BASE64) == seed_bytes
    # Drop the seed-installed rows the way conftest lifts the guards: owner role, trigger off.
    await owner_conn.execute(text("ALTER TABLE message_templates DISABLE TRIGGER USER"))
    await owner_conn.execute(text("DELETE FROM message_templates WHERE kind = 'document'"))
    await owner_conn.execute(text("ALTER TABLE message_templates ENABLE TRIGGER USER"))
    # The backfill spans every org's rows, so FORCE RLS is lifted for it (rolled back at the end).
    for table in ("pipeline_versions", "message_templates"):
        await owner_conn.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
    # Run twice: the second run must be a no-op (ON CONFLICT DO NOTHING).
    for _ in range(2):
        await owner_conn.execute(
            text(migration.BACKFILL_DOCUMENT_TEMPLATES_SQL),
            migration.BACKFILL_DOCUMENT_TEMPLATES_PARAMS,
        )
    rows = (
        await owner_conn.execute(
            text(
                "SELECT content FROM message_templates "
                "WHERE org_id = :org AND kind = 'document' AND key = 'appointment_paper'"
            ),
            {"org": org_a.org_id},
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].content == {"docx_base64": migration.APPOINTMENT_PAPER_DOCX_BASE64}
