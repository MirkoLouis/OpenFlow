"""Schema tests for the outbox tables, their definer functions and constraints."""

import importlib.util
from types import ModuleType

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.conftest import SERVER_DIR, TwoOrgs, set_context

MIGRATION_PATH = SERVER_DIR / "alembic" / "versions" / "0003_background_jobs.py"
FUNCTION_NAMES = (
    "background_jobs_claim",
    "background_jobs_extend_lease",
    "background_jobs_release",
)


def load_migration() -> ModuleType:
    """Import the migration module by file path (its name is not a valid identifier)."""
    spec = importlib.util.spec_from_file_location("migration_0003", MIGRATION_PATH)
    # Fail closed: a missing migration file must not pass silently.
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_claim_function_owned_by_auth_role(owner_conn: AsyncConnection) -> None:
    """All three queue functions are SECURITY DEFINER, owned by openflow_auth, fixed search_path."""
    rows = (
        await owner_conn.execute(
            text(
                "SELECT p.proname, r.rolname, p.prosecdef, p.proconfig "
                "FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner "
                "WHERE p.pronamespace = 'public'::regnamespace AND p.proname = ANY(:names)"
            ),
            {"names": list(FUNCTION_NAMES)},
        )
    ).all()
    assert {row.proname for row in rows} == set(FUNCTION_NAMES)
    # Every function must be a definer owned by the auth role with a pinned search_path.
    for row in rows:
        assert row.rolname == "openflow_auth", row.proname
        assert row.prosecdef is True, row.proname
        assert "search_path=public, pg_temp" in row.proconfig, row.proname


async def test_job_cross_org_application_fk_rejected(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """A job of org A cannot point at org B's application (composite FK, RLS-proof)."""
    await set_context(owner_conn, two_orgs.a)
    with pytest.raises(IntegrityError, match="background_jobs_org_id_application_id_fkey"):
        await owner_conn.execute(
            text(
                "INSERT INTO background_jobs (org_id, kind, idempotency_key, application_id) "
                "VALUES (:a, 'test_noop', 'cross-app', :application_b)"
            ),
            {"a": two_orgs.a, "application_b": two_orgs.engine_b["application"]},
        )


async def test_job_cross_org_transition_fk_rejected(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """A job of org A cannot point at org B's stage transition."""
    await set_context(owner_conn, two_orgs.b)
    transition_b = (
        await owner_conn.execute(
            text("SELECT id FROM stage_transitions WHERE org_id = :b"), {"b": two_orgs.b}
        )
    ).scalar_one()
    await set_context(owner_conn, two_orgs.a)
    with pytest.raises(IntegrityError, match="background_jobs_org_id_source_transition_id_fkey"):
        await owner_conn.execute(
            text(
                "INSERT INTO background_jobs (org_id, kind, idempotency_key, source_transition_id) "
                "VALUES (:a, 'test_noop', 'cross-transition', :transition_b)"
            ),
            {"a": two_orgs.a, "transition_b": transition_b},
        )


async def test_attempt_cross_org_job_fk_rejected(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """An attempt row of org A cannot reference org B's job."""
    await set_context(owner_conn, two_orgs.b)
    job_b = (
        await owner_conn.execute(
            text("SELECT id FROM background_jobs WHERE org_id = :b"), {"b": two_orgs.b}
        )
    ).scalar_one()
    await set_context(owner_conn, two_orgs.a)
    with pytest.raises(IntegrityError, match="background_job_attempts_org_id_job_id_fkey"):
        await owner_conn.execute(
            text(
                "INSERT INTO background_job_attempts (org_id, job_id, attempt, outcome) "
                "VALUES (:a, :job_b, 1, 'failed')"
            ),
            {"a": two_orgs.a, "job_b": job_b},
        )


async def test_duplicate_idempotency_key_rejected(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """(org_id, idempotency_key) is unique, so a replayed enqueue cannot duplicate a job."""
    await set_context(owner_conn, two_orgs.a)
    insert = text(
        "INSERT INTO background_jobs (org_id, kind, idempotency_key) "
        "VALUES (:a, 'test_noop', 'same-key')"
    )
    await owner_conn.execute(insert, {"a": two_orgs.a})
    with pytest.raises(IntegrityError, match="background_jobs_org_id_idempotency_key_key"):
        await owner_conn.execute(insert, {"a": two_orgs.a})


async def test_app_role_cannot_delete_jobs(app_conn: AsyncConnection, two_orgs: TwoOrgs) -> None:
    """openflow_app has no DELETE on background_jobs."""
    await set_context(app_conn, two_orgs.a)
    with pytest.raises(DBAPIError, match="permission denied"):
        await app_conn.execute(text("DELETE FROM background_jobs"))


async def test_running_requires_locked_by(owner_conn: AsyncConnection, two_orgs: TwoOrgs) -> None:
    """status = 'running' holds exactly when locked_by is set."""
    await set_context(owner_conn, two_orgs.a)
    with pytest.raises(IntegrityError, match="background_jobs_running_has_owner"):
        await owner_conn.execute(
            text(
                "INSERT INTO background_jobs (org_id, kind, idempotency_key, status) "
                "VALUES (:a, 'test_noop', 'running-no-owner', 'running')"
            ),
            {"a": two_orgs.a},
        )


async def test_attempts_have_no_unique_on_outcome(owner_conn: AsyncConnection) -> None:
    """A released attempt number may be released again (attempts is decremented on release)."""
    count = (
        await owner_conn.execute(
            text(
                "SELECT count(*) FROM pg_indexes WHERE tablename = 'background_job_attempts' "
                "AND indexdef ILIKE '%UNIQUE%' AND indexdef ILIKE '%outcome%'"
            )
        )
    ).scalar_one()
    # The table must exist for the count to mean anything.
    assert (
        await owner_conn.execute(text("SELECT to_regclass('public.background_job_attempts')"))
    ).scalar_one() is not None
    assert count == 0


async def test_migration_backfills_jobs_grants_for_existing_roles(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """The backfill SQL restores jobs.* grants for owner and hr_admin and is idempotent."""
    backfill_sql = load_migration().BACKFILL_JOBS_GRANTS_SQL
    await set_context(owner_conn, two_orgs.a)
    # Org A gets the three roles the backfill distinguishes (two_orgs seeds only the owner).
    await owner_conn.execute(
        text(
            "INSERT INTO roles (org_id, key, name) "
            "VALUES (:a, 'hr_admin', 'HR Admin'), (:a, 'viewer', 'Viewer')"
        ),
        {"a": two_orgs.a},
    )
    # Org A's roles hold neither key yet, as for orgs created before 0003.
    await owner_conn.execute(
        text("DELETE FROM role_grants WHERE permission_key IN ('jobs.view', 'jobs.retry')")
    )
    # Run twice: the second run must change nothing.
    await owner_conn.execute(text(backfill_sql))
    await owner_conn.execute(text(backfill_sql))
    rows = (
        await owner_conn.execute(
            text(
                "SELECT r.key, g.permission_key, g.scope, count(*) AS n "
                "FROM roles r JOIN role_grants g ON g.role_id = r.id "
                "WHERE r.org_id = :a AND g.permission_key IN ('jobs.view', 'jobs.retry') "
                "GROUP BY r.key, g.permission_key, g.scope"
            ),
            {"a": two_orgs.a},
        )
    ).all()
    # Owner and hr_admin hold both keys once at scope all; the viewer holds neither.
    assert {(row.key, row.permission_key, row.scope, row.n) for row in rows} == {
        (role, key, "all", 1)
        for role in ("owner", "hr_admin")
        for key in ("jobs.view", "jobs.retry")
    }


async def test_claim_extend_release_cycle_across_orgs(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """The app role claims both orgs' due jobs, extends without touching updated_at, releases."""
    claim = "SELECT id, org_id FROM background_jobs_claim('w1', ARRAY['test_noop'], 10, '2 min')"
    claimed = (await app_conn.execute(text(claim))).all()
    assert {row.org_id for row in claimed} == {two_orgs.a, two_orgs.b}
    ids = [row.id for row in claimed]
    # A foreign worker cannot extend them; the owning worker can, and updated_at stays put.
    stamp = "SELECT updated_at FROM background_jobs WHERE id = :id"
    await set_context(app_conn, two_orgs.a)
    job_a = next(row.id for row in claimed if row.org_id == two_orgs.a)
    before = (await app_conn.execute(text(stamp), {"id": job_a})).scalar_one()
    extend = "SELECT * FROM background_jobs_extend_lease(:w, :ids, '2 min')"
    assert (await app_conn.execute(text(extend), {"w": "other", "ids": ids})).all() == []
    assert len((await app_conn.execute(text(extend), {"w": "w1", "ids": ids})).all()) == 2
    assert (await app_conn.execute(text(stamp), {"id": job_a})).scalar_one() == before
    # Release requeues, undoes the attempt count and logs a released attempt from the claim time.
    release = "SELECT * FROM background_jobs_release('w1', :ids)"
    assert len((await app_conn.execute(text(release), {"ids": ids})).all()) == 2
    row = (
        await app_conn.execute(
            text("SELECT status, attempts, locked_by FROM background_jobs WHERE id = :id"),
            {"id": job_a},
        )
    ).one()
    assert (row.status, row.attempts, row.locked_by) == ("queued", 0, None)
    attempt = (
        await app_conn.execute(
            text(
                "SELECT attempt, started_at FROM background_job_attempts "
                "WHERE job_id = :id AND outcome = 'released'"
            ),
            {"id": job_a},
        )
    ).one()
    assert (attempt.attempt, attempt.started_at) == (1, before)


async def test_claim_recovers_expired_lease_then_buries_exhausted(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """An expired lease logs lease_expired and is reclaimed; an exhausted one goes dead."""
    await set_context(app_conn, two_orgs.a)
    expire = (
        "UPDATE background_jobs SET status = 'running', locked_by = 'gone', "
        "locked_until = now() - interval '1 min', attempts = :attempts, max_attempts = 2"
    )
    claim = "SELECT id FROM background_jobs_claim('w2', ARRAY['test_noop'], 10, '1 min')"
    # Attempt 1 of 2 expired: the claim logs it and leases the job again as attempt 2.
    await app_conn.execute(text(expire), {"attempts": 1})
    assert len((await app_conn.execute(text(claim))).all()) == 2
    row = (await app_conn.execute(text("SELECT status, attempts FROM background_jobs"))).one()
    assert (row.status, row.attempts) == ("running", 2)
    # Attempt 2 of 2 expired: nothing is left to try, so the claim buries the job.
    await app_conn.execute(text(expire), {"attempts": 2})
    await app_conn.execute(text(claim))
    row = (
        await app_conn.execute(
            text(
                "SELECT status, last_error ->> 'code' AS code, finished_at IS NOT NULL AS done, "
                "locked_by FROM background_jobs"
            )
        )
    ).one()
    assert (row.status, row.code, row.done, row.locked_by) == (
        "dead",
        "background_job.lease_expired",
        True,
        None,
    )
    attempts = (
        (
            await app_conn.execute(
                text(
                    "SELECT attempt FROM background_job_attempts "
                    "WHERE outcome = 'lease_expired' ORDER BY attempt"
                )
            )
        )
        .scalars()
        .all()
    )
    assert attempts == [1, 2]


async def test_claim_never_leases_exhausted_expired_row(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """An expired lease on the last attempt ends dead and is not returned (no attempt max+1)."""
    await set_context(app_conn, two_orgs.a)
    await app_conn.execute(
        text(
            "UPDATE background_jobs SET status = 'running', locked_by = 'gone', "
            "locked_until = now() - interval '1 min', attempts = 3, max_attempts = 3"
        )
    )
    claimed = (
        (
            await app_conn.execute(
                text(
                    "SELECT org_id FROM background_jobs_claim("
                    "'w3', ARRAY['test_noop'], 10, '1 min')"
                )
            )
        )
        .scalars()
        .all()
    )
    # Only org B's queued seed job is leased.
    assert claimed == [two_orgs.b]
    row = (await app_conn.execute(text("SELECT status, attempts FROM background_jobs"))).one()
    assert (row.status, row.attempts) == ("dead", 3)


async def test_force_rls_still_on_after_migrations(owner_conn: AsyncConnection) -> None:
    """The backfill's NO FORCE / FORCE dance leaves roles and role_grants (and all) forced."""
    unforced = (
        (
            await owner_conn.execute(
                text(
                    "SELECT relname FROM pg_class WHERE relkind = 'r' "
                    "AND relnamespace = 'public'::regnamespace AND relname <> 'alembic_version' "
                    "AND NOT (relrowsecurity AND relforcerowsecurity)"
                )
            )
        )
        .scalars()
        .all()
    )
    assert unforced == []
    forced = (
        await owner_conn.execute(
            text(
                "SELECT count(*) FROM pg_class WHERE relname IN ('roles', 'role_grants') "
                "AND relforcerowsecurity"
            )
        )
    ).scalar_one()
    assert forced == 2
