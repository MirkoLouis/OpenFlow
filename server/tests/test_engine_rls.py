"""Engine schema: immutability, append-only grants, composite FKs and per-org seed install."""

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from openflow.core.db import session_factory_for, set_org_context
from openflow.core.errors import AppError
from openflow.engine.seeds import load_seed_pipelines
from openflow.repositories import pipelines as pipelines_repository
from openflow.services.pipelines import VERSION_CACHE, get_version, install_seed_pipelines
from tests.conftest import SeededUser, TwoOrgs, set_context

# Immutable tables with one harmless UPDATE each (the trigger fires before any value check).
IMMUTABLE_UPDATES = {
    "pipeline_versions": "UPDATE pipeline_versions SET definition = '{}'",
    "form_definitions": "UPDATE form_definitions SET title = 'changed'",
}


@pytest.mark.parametrize("table", list(IMMUTABLE_UPDATES))
async def test_update_blocked_even_for_owner(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs, table: str
) -> None:
    """The immutability trigger rejects UPDATE for the owner role too."""
    await set_context(owner_conn, two_orgs.a)
    # The statement text comes from the fixed IMMUTABLE_UPDATES map above.
    with pytest.raises(DBAPIError, match="immutable_row"):
        await owner_conn.execute(text(IMMUTABLE_UPDATES[table]))


@pytest.mark.parametrize("table", list(IMMUTABLE_UPDATES))
async def test_delete_blocked_even_for_owner(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs, table: str
) -> None:
    """The immutability trigger rejects DELETE for the owner role too."""
    await set_context(owner_conn, two_orgs.a)
    # The table name comes from the fixed IMMUTABLE_UPDATES map above.
    with pytest.raises(DBAPIError, match="immutable_row"):
        await owner_conn.execute(text(f"DELETE FROM {table}"))


@pytest.mark.parametrize("table", list(IMMUTABLE_UPDATES))
async def test_truncate_blocked_even_for_owner(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs, table: str
) -> None:
    """A statement-level trigger rejects TRUNCATE (which skips row triggers) for the owner."""
    await set_context(owner_conn, two_orgs.a)
    # The table name comes from the fixed IMMUTABLE_UPDATES map above.
    with pytest.raises(DBAPIError, match="immutable_row"):
        await owner_conn.execute(text(f"TRUNCATE {table} CASCADE"))


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE pipeline_versions SET definition = '{}'",
        "DELETE FROM pipeline_versions",
        "UPDATE form_definitions SET title = 'changed'",
        "DELETE FROM form_definitions",
        "UPDATE pipeline_templates SET name = 'changed'",
        "DELETE FROM pipeline_templates",
    ],
)
async def test_versions_forms_templates_have_no_update_or_delete_grant(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, statement: str
) -> None:
    """The app role gets permission denied on UPDATE/DELETE of versions, forms, templates."""
    await set_context(app_conn, two_orgs.a)
    with pytest.raises(DBAPIError, match="permission denied"):
        await app_conn.execute(text(statement))


@pytest.mark.parametrize(
    "statement", ["UPDATE stage_transitions SET to_stage = 'x'", "DELETE FROM stage_transitions"]
)
async def test_stage_transitions_append_only_for_app(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, statement: str
) -> None:
    """The app role can read and insert stage_transitions but not change or delete them."""
    await set_context(app_conn, two_orgs.a)
    with pytest.raises(DBAPIError, match="permission denied"):
        await app_conn.execute(text(statement))


async def test_unique_application_per_job_candidate(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """A candidate can apply to a job only once."""
    await set_context(app_conn, two_orgs.a)
    ids = two_orgs.engine_a
    with pytest.raises(IntegrityError, match="applications_job_id_candidate_id_key"):
        await app_conn.execute(
            text(
                "INSERT INTO applications "
                "(org_id, job_id, candidate_id, pipeline_version_id, current_stage_key) "
                "VALUES (:a, :job, :candidate, :version, 'applied')"
            ),
            {
                "a": two_orgs.a,
                "job": ids["job"],
                "candidate": ids["candidate"],
                "version": ids["version"],
            },
        )


async def test_application_version_must_be_positive(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """The optimistic concurrency counter cannot drop below 1."""
    await set_context(app_conn, two_orgs.a)
    with pytest.raises(IntegrityError, match="applications_version_positive"):
        await app_conn.execute(text("UPDATE applications SET version = 0"))


async def test_candidate_email_unique_per_org_case_insensitive(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """The partial unique index rejects a duplicate email within an org, ignoring case."""
    await set_context(app_conn, two_orgs.a)
    insert = text("INSERT INTO candidates (org_id, full_name, email) VALUES (:a, 'X', :email)")
    await app_conn.execute(insert, {"a": two_orgs.a, "email": "Dup@Example.com"})
    with pytest.raises(IntegrityError, match="ux_candidates_org_email"):
        await app_conn.execute(insert, {"a": two_orgs.a, "email": "dup@example.com"})


async def test_candidates_without_email_do_not_collide(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """Candidates with no email are exempt from the unique index."""
    await set_context(app_conn, two_orgs.a)
    insert = text("INSERT INTO candidates (org_id, full_name) VALUES (:a, 'X')")
    await app_conn.execute(insert, {"a": two_orgs.a})
    await app_conn.execute(insert, {"a": two_orgs.a})


# One INSERT per composite FK: an org A row whose single foreign column points into org B.
# Every other column uses org A rows, and unique keys are fresh so only the FK can fail.
CROSS_ORG_FK_INSERTS = {
    "versions_template": (
        "INSERT INTO pipeline_versions (org_id, template_id, version, definition) "
        "VALUES (:a, :template_b, 5, '{}')"
    ),
    "versions_published_by": (
        "INSERT INTO pipeline_versions (org_id, template_id, version, definition, published_by) "
        "VALUES (:a, :template_a, 6, '{}', :user_b)"
    ),
    "templates_source_version": (
        "INSERT INTO pipeline_templates (org_id, kind, name, source_template_version_id) "
        "VALUES (:a, 'pipeline', 'x', :version_b)"
    ),
    "forms_version": (
        "INSERT INTO form_definitions "
        "(org_id, pipeline_version_id, key, title, json_schema, ui_schema) "
        "VALUES (:a, :version_b, 'y', 'y', '{}', '{}')"
    ),
    "jobs_version": (
        "INSERT INTO jobs (org_id, title, pipeline_version_id) VALUES (:a, 'x', :version_b)"
    ),
    "jobs_created_by": (
        "INSERT INTO jobs (org_id, title, pipeline_version_id, created_by) "
        "VALUES (:a, 'x', :version_a, :user_b)"
    ),
    "job_team_job": "INSERT INTO job_team (job_id, user_id, org_id) VALUES (:job_b, :user_a, :a)",
    "job_team_user": "INSERT INTO job_team (job_id, user_id, org_id) VALUES (:job_a, :user_b, :a)",
    "candidates_created_by": (
        "INSERT INTO candidates (org_id, full_name, created_by) VALUES (:a, 'x', :user_b)"
    ),
    "applications_job": (
        "INSERT INTO applications "
        "(org_id, job_id, candidate_id, pipeline_version_id, current_stage_key) "
        "VALUES (:a, :job_b, :extra_candidate, :version_a, 'applied')"
    ),
    "applications_candidate": (
        "INSERT INTO applications "
        "(org_id, job_id, candidate_id, pipeline_version_id, current_stage_key) "
        "VALUES (:a, :job_a, :candidate_b, :version_a, 'applied')"
    ),
    "applications_version": (
        "INSERT INTO applications "
        "(org_id, job_id, candidate_id, pipeline_version_id, current_stage_key) "
        "VALUES (:a, :job_a, :extra_candidate, :version_b, 'applied')"
    ),
    "applications_created_by": (
        "INSERT INTO applications "
        "(org_id, job_id, candidate_id, pipeline_version_id, current_stage_key, created_by) "
        "VALUES (:a, :job_a, :extra_candidate, :version_a, 'applied', :user_b)"
    ),
    "transitions_application": (
        "INSERT INTO stage_transitions (org_id, application_id, to_stage) "
        "VALUES (:a, :application_b, 'x')"
    ),
    "transitions_actor": (
        "INSERT INTO stage_transitions (org_id, application_id, to_stage, actor_id) "
        "VALUES (:a, :application_a, 'x', :user_b)"
    ),
    "submissions_application": (
        "INSERT INTO form_submissions "
        "(org_id, application_id, stage_key, form_definition_id, evaluator_id, data) "
        "VALUES (:a, :application_b, 'z', :form_a, :user_a, '{}')"
    ),
    "submissions_form": (
        "INSERT INTO form_submissions "
        "(org_id, application_id, stage_key, form_definition_id, evaluator_id, data) "
        "VALUES (:a, :application_a, 'z', :form_b, :user_a, '{}')"
    ),
    "submissions_evaluator": (
        "INSERT INTO form_submissions "
        "(org_id, application_id, stage_key, form_definition_id, evaluator_id, data) "
        "VALUES (:a, :application_a, 'z', :form_a, :user_b, '{}')"
    ),
}


@pytest.mark.parametrize("case", list(CROSS_ORG_FK_INSERTS))
async def test_cross_org_reference_rejected_by_composite_fk(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, case: str
) -> None:
    """RI checks bypass RLS, so each composite FK itself must reject another org's parent."""
    await set_context(app_conn, two_orgs.a)
    extra_candidate = (
        await app_conn.execute(
            text("INSERT INTO candidates (org_id, full_name) VALUES (:a, 'extra') RETURNING id"),
            {"a": two_orgs.a},
        )
    ).scalar_one()
    params: dict[str, object] = {
        "a": two_orgs.a,
        "user_a": two_orgs.user_a,
        "user_b": two_orgs.user_b,
        "extra_candidate": extra_candidate,
        **{f"{name}_a": value for name, value in two_orgs.engine_a.items()},
        **{f"{name}_b": value for name, value in two_orgs.engine_b.items()},
    }
    # The statement text comes from the fixed CROSS_ORG_FK_INSERTS map above.
    with pytest.raises(IntegrityError, match="foreign key"):
        await app_conn.execute(text(CROSS_ORG_FK_INSERTS[case]), params)


# --- seed install and version loading ---


async def count_rows(session: AsyncSession, query: str) -> int:
    """Run a fixed COUNT query under the session's current org context."""
    return (await session.execute(text(query))).scalar_one()


async def test_create_org_installs_both_seeds(owner_engine: AsyncEngine, org_a: SeededUser) -> None:
    """A new org gets two built-in templates, two version 1 rows, 8 forms and two audit rows."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_a.org_id)
        assert (
            await count_rows(
                session,
                "SELECT count(*) FROM pipeline_templates WHERE is_builtin AND kind = 'pipeline'",
            )
            == 2
        )
        assert (
            await count_rows(session, "SELECT count(*) FROM pipeline_versions WHERE version = 1")
            == 2
        )
        assert await count_rows(session, "SELECT count(*) FROM form_definitions") == 8
        assert (
            await count_rows(
                session, "SELECT count(*) FROM audit_log WHERE action = 'pipeline.seed_install'"
            )
            == 2
        )
        published_by = (
            (await session.execute(text("SELECT DISTINCT published_by FROM pipeline_versions")))
            .scalars()
            .all()
        )
        assert published_by == [org_a.user_id]


async def version_id_for(session: AsyncSession, template_name: str) -> UUID:
    """Id of version 1 of the named template in the current org."""
    return (
        await session.execute(
            text(
                "SELECT v.id FROM pipeline_versions v JOIN pipeline_templates t "
                "ON t.id = v.template_id WHERE t.name = :name"
            ),
            {"name": template_name},
        )
    ).scalar_one()


async def test_get_version_round_trips_seed_definitions(
    owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Stored JSON re-parses to a definition equal to the seed, with forms and form ids."""
    VERSION_CACHE.clear()
    seeds = load_seed_pipelines()
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_a.org_id)
        for seed in seeds:
            version_id = await version_id_for(session, seed.name)
            loaded = await get_version(session, version_id)
            assert loaded.id == version_id
            assert loaded.definition == seed.definition
            assert loaded.forms == seed.forms
            assert set(loaded.form_ids) == set(seed.forms)


async def test_get_version_is_cached_per_org(
    owner_engine: AsyncEngine, org_a: SeededUser, org_b: SeededUser
) -> None:
    """A repeated load returns the cached object; another org never sees the entry."""
    VERSION_CACHE.clear()
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_a.org_id)
        version_id = await version_id_for(session, load_seed_pipelines()[0].name)
        first = await get_version(session, version_id)
        assert await get_version(session, version_id) is first
        # Same session, other org context: the cached entry must not be served.
        await set_org_context(session, org_b.org_id)
        with pytest.raises(AppError, match="not found"):
            await get_version(session, version_id)


async def test_get_version_unknown_id_not_found(
    owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """An id that does not exist raises resource.not_found."""
    VERSION_CACHE.clear()
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_a.org_id)
        with pytest.raises(AppError, match="not found"):
            await get_version(session, UUID(int=1))


async def test_get_version_miss_probes_then_reads_row_and_hit_only_probes(
    owner_engine: AsyncEngine, org_a: SeededUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A miss probes then reads the row once; a hit only probes.

    The cache is keyed by org, so the RLS probe runs first and supplies the org.
    """
    VERSION_CACHE.clear()
    counts = {"probe": 0, "row": 0}
    original_probe = pipelines_repository.find_version_org
    original_row = pipelines_repository.get_version_row

    async def counting_probe(*args: Any) -> UUID | None:
        """Count visibility probes."""
        counts["probe"] += 1
        return await original_probe(*args)

    async def counting_row(*args: Any) -> Any:
        """Count full version row reads."""
        counts["row"] += 1
        return await original_row(*args)

    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_a.org_id)
        version_id = await version_id_for(session, load_seed_pipelines()[0].name)
        monkeypatch.setattr(pipelines_repository, "find_version_org", counting_probe)
        monkeypatch.setattr(pipelines_repository, "get_version_row", counting_row)
        await get_version(session, version_id)
        assert counts == {"probe": 1, "row": 1}
        await get_version(session, version_id)
        assert counts == {"probe": 2, "row": 1}


async def test_loaded_version_is_read_only(owner_engine: AsyncEngine, org_a: SeededUser) -> None:
    """Callers cannot add or replace forms or form ids on the cached object."""
    VERSION_CACHE.clear()
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_a.org_id)
        version_id = await version_id_for(session, load_seed_pipelines()[0].name)
        loaded = await get_version(session, version_id)
        with pytest.raises(TypeError):
            loaded.forms["x"] = next(iter(loaded.forms.values()))  # type: ignore[index]
        with pytest.raises(TypeError):
            loaded.form_ids["x"] = UUID(int=1)  # type: ignore[index]
        with pytest.raises(AttributeError):
            loaded.id = UUID(int=2)  # type: ignore[misc]


async def test_install_seed_raises_seed_invalid_when_org_lacks_a_role(
    owner_engine: AsyncEngine, org_a: SeededUser
) -> None:
    """Seeds reference preset roles; a missing one fails as pipeline.seed_invalid, not a late FK."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_a.org_id)
        used_roles = {
            role
            for seed in load_seed_pipelines()
            for stage in seed.definition.stages
            for role in (stage.allowed_roles or [])
        }
        assert used_roles, "seeds are expected to reference roles"
        # Remove one referenced role (no user holds it) so validation must reject the seed.
        missing = sorted(used_roles - {"owner"})[0]
        params = {"key": missing}
        await session.execute(
            text(
                "DELETE FROM role_grants WHERE role_id IN (SELECT id FROM roles WHERE key = :key)"
            ),
            params,
        )
        await session.execute(text("DELETE FROM roles WHERE key = :key"), params)
        with pytest.raises(AppError, match=missing) as raised:
            await install_seed_pipelines(session, org_a.org_id, None)
        assert raised.value.code == "pipeline.seed_invalid"
