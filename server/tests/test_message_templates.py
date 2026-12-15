"""message_templates and email_mock_deliveries: seed install, immutability, FKs, backfill."""

import importlib.util
from types import ModuleType
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from openflow.actions.context import TemplateContext
from openflow.core.db import session_factory_for, set_org_context
from openflow.email.templates import render_email
from openflow.engine.seeds import load_seed_pipelines
from openflow.repositories import message_templates as templates_repository
from tests.conftest import SERVER_DIR, SeededUser, TwoOrgs, set_context

SAMPLE_CONTEXT = TemplateContext(
    candidate_full_name="Ada Lovelace",
    candidate_email="ada@c.test",
    job_title="Teacher I",
    job_department="Math",
    org_name="Acme School",
    stage_name="Screening",
    application_id=UUID("00000000-0000-7000-8000-000000000001"),
    pipeline_version_id=UUID("00000000-0000-7000-8000-000000000002"),
    job_id=UUID("00000000-0000-7000-8000-000000000003"),
)
MIGRATION_PATH = SERVER_DIR / "alembic" / "versions" / "0004_email.py"


def load_migration() -> ModuleType:
    """Import the migration module by file path (its name is not a valid identifier)."""
    spec = importlib.util.spec_from_file_location("migration_0004", MIGRATION_PATH)
    # Fail closed: a missing migration file must not pass silently.
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_seed_install_writes_email_templates(
    owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Each seed email becomes one 'email' row on its version, with subject, html and text."""
    seeds = [seed for seed in load_seed_pipelines() if seed.emails]
    assert seeds, "a shipped seed is expected to carry emails"
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_a.org_id)
        # Every seed with emails must have each one stored on its own version.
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
            for key, email in seed.emails.items():
                template = await templates_repository.get_template(
                    session, version_id, "email", key
                )
                assert template is not None, key
                assert template.content == {
                    "subject": email.subject,
                    "html": email.html,
                    "text": email.text,
                }
        total = (
            await session.execute(
                text("SELECT count(*) FROM message_templates WHERE kind = 'email'")
            )
        ).scalar_one()
        assert total == sum(len(seed.emails) for seed in seeds)


@pytest.mark.parametrize(
    "statement",
    ["UPDATE message_templates SET key = 'changed'", "DELETE FROM message_templates"],
)
async def test_message_templates_are_immutable(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs, statement: str
) -> None:
    """The immutability trigger rejects UPDATE and DELETE even for the owner role."""
    await set_context(owner_conn, two_orgs.a)
    # The statement text comes from the fixed parameter list above.
    with pytest.raises(DBAPIError, match="immutable_row"):
        await owner_conn.execute(text(statement))


async def test_cross_org_template_version_fk_rejected(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """A template of org A cannot point at org B's pipeline version (composite FK)."""
    await set_context(owner_conn, two_orgs.a)
    with pytest.raises(IntegrityError, match="message_templates_org_id_pipeline_version_id_fkey"):
        await owner_conn.execute(
            text(
                "INSERT INTO message_templates (org_id, pipeline_version_id, key, kind, content) "
                "VALUES (:a, :version_b, 'x', 'email', '{}')"
            ),
            {"a": two_orgs.a, "version_b": two_orgs.engine_b["version"]},
        )


async def test_mock_delivery_key_is_unique_per_org(
    app_engine: AsyncEngine, two_orgs: TwoOrgs
) -> None:
    """A replayed idempotency key inserts nothing the second time."""
    async with session_factory_for(app_engine)() as session, session.begin():
        await set_org_context(session, two_orgs.a)
        first = await templates_repository.record_mock_delivery(
            session, org_id=two_orgs.a, idempotency_key="k-1", message_id="m-1"
        )
        replay = await templates_repository.record_mock_delivery(
            session, org_id=two_orgs.a, idempotency_key="k-1", message_id="m-2"
        )
        assert (first, replay) == (True, False)
        count = (
            await session.execute(
                text("SELECT count(*) FROM email_mock_deliveries WHERE idempotency_key = 'k-1'")
            )
        ).scalar_one()
        assert count == 1


async def test_backfilled_version_template_renders(
    owner_conn: AsyncConnection, org_a: SeededUser
) -> None:
    """The frozen backfill restores a missing template exactly once, however often it runs."""
    migration = load_migration()
    await set_context(owner_conn, org_a.org_id)
    # Drop the seed-installed rows the way conftest lifts the guards: owner role, trigger off.
    await owner_conn.execute(text("ALTER TABLE message_templates DISABLE TRIGGER USER"))
    await owner_conn.execute(text("DELETE FROM message_templates"))
    await owner_conn.execute(text("ALTER TABLE message_templates ENABLE TRIGGER USER"))
    # The backfill spans every org's rows, so FORCE RLS is lifted for it (rolled back at the end).
    for table in ("pipeline_versions", "message_templates"):
        await owner_conn.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
    # Run twice: the second run must be a no-op (ON CONFLICT DO NOTHING).
    for _ in range(2):
        await owner_conn.execute(
            text(migration.BACKFILL_EMAIL_TEMPLATES_SQL), migration.BACKFILL_EMAIL_TEMPLATES_PARAMS
        )
    rows = (
        await owner_conn.execute(
            text(
                "SELECT content FROM message_templates "
                "WHERE org_id = :org AND kind = 'email' AND key = 'acknowledgement'"
            ),
            {"org": org_a.org_id},
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].content == {
        "subject": migration.ACKNOWLEDGEMENT_SUBJECT,
        "html": migration.ACKNOWLEDGEMENT_HTML,
        "text": migration.ACKNOWLEDGEMENT_TEXT,
    }
    # The restored content must also render: the name is only true if it does.
    rendered = render_email(rows[0].content, SAMPLE_CONTEXT)
    assert "Teacher I" in rendered.subject
    assert "Teacher I" in rendered.html and "Teacher I" in rendered.text
    assert "Ada Lovelace" in rendered.html and "Ada Lovelace" in rendered.text
