"""Row level security: org A must never read, insert, update or delete org B's rows.

Everything here runs as the unprivileged app role with hand-written SQL, so a policy
or grant regression cannot be hidden by ORM behaviour.
"""

from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from tests.conftest import TwoOrgs, set_context

# Fixed allowlist of org-scoped tables (asserted equal to the database below).
ORG_SCOPED_TABLES = [
    "orgs",
    "users",
    "roles",
    "role_grants",
    "user_roles",
    "sessions",
    "audit_log",
    "pipeline_templates",
    "pipeline_versions",
    "form_definitions",
    "jobs",
    "job_team",
    "candidates",
    "applications",
    "stage_transitions",
    "form_submissions",
    "background_jobs",
    "background_job_attempts",
    "message_templates",
    "email_mock_deliveries",
    "documents",
    "notifications",
    "login_challenges",
    "mfa_credentials",
    "mfa_recovery_codes",
]


async def org_scoped_tables(connection: AsyncConnection) -> list[str]:
    """Tables in public with RLS both enabled and forced."""
    result = await connection.execute(
        text(
            "SELECT relname FROM pg_class WHERE relkind = 'r' AND relrowsecurity "
            "AND relforcerowsecurity AND relnamespace = 'public'::regnamespace"
        )
    )
    return [row[0] for row in result]


async def all_public_tables(connection: AsyncConnection) -> list[str]:
    """Every ordinary table in public except Alembic's bookkeeping table."""
    result = await connection.execute(
        text(
            "SELECT relname FROM pg_class WHERE relkind = 'r' "
            "AND relnamespace = 'public'::regnamespace AND relname <> 'alembic_version'"
        )
    )
    return [row[0] for row in result]


async def test_every_table_has_forced_rls(owner_conn: AsyncConnection) -> None:
    """Every public table has forced RLS and the static allowlist matches the database."""
    tables = await all_public_tables(owner_conn)
    assert set(tables) == set(await org_scoped_tables(owner_conn))
    assert set(tables) == set(ORG_SCOPED_TABLES)


@pytest.mark.parametrize("table", ORG_SCOPED_TABLES)
async def test_org_a_cannot_read_org_b(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, table: str
) -> None:
    """With context A, only org A's rows are visible (orgs is keyed on id)."""
    await set_context(app_conn, two_orgs.a)
    column = "id" if table == "orgs" else "org_id"
    # Table and column come from the fixed allowlist above, not from input.
    rows = (await app_conn.execute(text(f"SELECT {column} FROM {table}"))).scalars().all()
    assert rows
    # Every visible row must carry org A's id.
    assert all(row == two_orgs.a for row in rows)


async def test_insert_into_other_org_rejected(app_conn: AsyncConnection, two_orgs: TwoOrgs) -> None:
    """WITH CHECK blocks inserting a row that belongs to another org."""
    await set_context(app_conn, two_orgs.a)
    with pytest.raises(DBAPIError, match="row-level security"):
        await app_conn.execute(
            text("INSERT INTO roles (org_id, key, name) VALUES (:org, 'x', 'x')"),
            {"org": two_orgs.b},
        )


async def test_update_other_org_affects_zero_rows(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """UPDATE sees no rows of the other org, so nothing changes."""
    await set_context(app_conn, two_orgs.a)
    result = await app_conn.execute(
        text("UPDATE roles SET name = 'hacked' WHERE org_id = :org"), {"org": two_orgs.b}
    )
    assert result.rowcount == 0


async def test_update_cannot_move_row_to_other_org(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """WITH CHECK also blocks rewriting org_id of an own row to another org."""
    await set_context(app_conn, two_orgs.a)
    with pytest.raises(DBAPIError, match="row-level security"):
        await app_conn.execute(text("UPDATE roles SET org_id = :org"), {"org": two_orgs.b})


async def test_delete_other_org_affects_zero_rows(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """DELETE sees no rows of the other org, so nothing is removed."""
    await set_context(app_conn, two_orgs.a)
    result = await app_conn.execute(
        text("DELETE FROM role_grants WHERE org_id = :org"), {"org": two_orgs.b}
    )
    assert result.rowcount == 0


# Tenant column per table (orgs is keyed on its own id); fixed allowlist, never from input.
TENANT_COLUMN = {table: ("id" if table == "orgs" else "org_id") for table in ORG_SCOPED_TABLES}
# The app role may only read and append audit_log, so UPDATE and DELETE are permission errors.
APPEND_ONLY_TABLES = {
    "audit_log",
    "pipeline_templates",
    "pipeline_versions",
    "form_definitions",
    "stage_transitions",
    "background_job_attempts",
    "message_templates",
    "email_mock_deliveries",
    "documents",
}
WRITABLE_TABLES = [table for table in ORG_SCOPED_TABLES if table not in APPEND_ONLY_TABLES]

# One INSERT per table that carries org B's identifiers; run under org A's context.
# orgs is keyed on id, so a fresh org id (not A's) stands in for "another org's row".
INSERT_FOR_OTHER_ORG = {
    "orgs": "INSERT INTO orgs (id, name, slug) VALUES (:new_org, 'x', 'x-other')",
    "users": (
        "INSERT INTO users (org_id, username, display_name, password_hash) "
        "VALUES (:b, 'x-user', 'X', 'hash')"
    ),
    "roles": "INSERT INTO roles (org_id, key, name) VALUES (:b, 'x', 'x')",
    "role_grants": (
        "INSERT INTO role_grants (role_id, org_id, permission_key, scope) "
        "VALUES (:role_b, :b, 'job.edit', 'all')"
    ),
    "user_roles": "INSERT INTO user_roles (user_id, role_id, org_id) VALUES (:user_b, :role_b, :b)",
    "sessions": (
        "INSERT INTO sessions (org_id, user_id, token_hash, expires_at) "
        "VALUES (:b, :user_b, 'other-org-token', now() + interval '1 hour')"
    ),
    "audit_log": (
        "INSERT INTO audit_log (org_id, actor_id, action, entity_type) "
        "VALUES (:b, :user_b, 'x', 'org')"
    ),
    "pipeline_templates": (
        "INSERT INTO pipeline_templates (org_id, kind, name) VALUES (:b, 'pipeline', 'x')"
    ),
    "pipeline_versions": (
        "INSERT INTO pipeline_versions (org_id, template_id, version, definition) "
        "VALUES (:b, :template_b, 2, '{}')"
    ),
    "form_definitions": (
        "INSERT INTO form_definitions "
        "(org_id, pipeline_version_id, key, title, json_schema, ui_schema) "
        "VALUES (:b, :version_b, 'x', 'x', '{}', '{}')"
    ),
    "jobs": ("INSERT INTO jobs (org_id, title, pipeline_version_id) VALUES (:b, 'x', :version_b)"),
    "job_team": "INSERT INTO job_team (job_id, user_id, org_id) VALUES (:job_b, :user_b, :b)",
    "candidates": "INSERT INTO candidates (org_id, full_name) VALUES (:b, 'x')",
    "applications": (
        "INSERT INTO applications "
        "(org_id, job_id, candidate_id, pipeline_version_id, current_stage_key) "
        "VALUES (:b, :job_b, :candidate_b, :version_b, 'applied')"
    ),
    "stage_transitions": (
        "INSERT INTO stage_transitions (org_id, application_id, to_stage) "
        "VALUES (:b, :application_b, 'x')"
    ),
    "form_submissions": (
        "INSERT INTO form_submissions "
        "(org_id, application_id, stage_key, form_definition_id, evaluator_id, data) "
        "VALUES (:b, :application_b, 'x', :form_b, :user_b, '{}')"
    ),
    "background_jobs": (
        "INSERT INTO background_jobs (org_id, kind, idempotency_key) "
        "VALUES (:b, 'test_noop', 'other-org-key')"
    ),
    "background_job_attempts": (
        "INSERT INTO background_job_attempts (org_id, job_id, attempt, outcome) "
        "VALUES (:b, :background_job_b, 1, 'failed')"
    ),
    "message_templates": (
        "INSERT INTO message_templates (org_id, pipeline_version_id, key, kind, content) "
        "VALUES (:b, :version_b, 'other-org', 'email', '{}')"
    ),
    "email_mock_deliveries": (
        "INSERT INTO email_mock_deliveries (org_id, idempotency_key, message_id) "
        "VALUES (:b, 'other-org-key', 'other-org-message')"
    ),
    "documents": (
        "INSERT INTO documents (org_id, application_id, template_key, storage_path, media_type, "
        "size, sha256, created_by_job_id) "
        "VALUES (:b, :application_b, 'x', 'other-org.pdf', 'application/pdf', 1, "
        "repeat('0', 64), :background_job_b)"
    ),
    "notifications": (
        "INSERT INTO notifications (org_id, user_id, kind, title, body, link, created_by_job_id) "
        "VALUES (:b, :user_b, 'stage_reminder', 'x', 'x', '/jobs', :background_job_b)"
    ),
    "login_challenges": (
        "INSERT INTO login_challenges (org_id, user_id, token_hash, purpose, expires_at) "
        "VALUES (:b, :user_b, 'other-org-challenge', 'code', now() + interval '5 minutes')"
    ),
    "mfa_credentials": (
        "INSERT INTO mfa_credentials (org_id, user_id, secret, last_time_step) "
        "VALUES (:b, :user_b, 'other-org-secret', 0)"
    ),
    "mfa_recovery_codes": (
        "INSERT INTO mfa_recovery_codes (org_id, user_id, code_hash) "
        "VALUES (:b, :user_b, 'other-org-code')"
    ),
}


def other_org_params(orgs: TwoOrgs) -> dict[str, object]:
    """Bind values for the per-table statements; new_org is an id that is not org A's."""
    return {
        "a": orgs.a,
        "b": orgs.b,
        "user_b": orgs.user_b,
        "role_b": orgs.role_b,
        **{f"{name}_b": value for name, value in orgs.engine_b.items()},
        "new_org": UUID(int=orgs.b.int ^ 1),
    }


async def test_insert_map_covers_every_org_scoped_table() -> None:
    """The fixed statement map must not silently miss a table."""
    assert set(INSERT_FOR_OTHER_ORG) == set(ORG_SCOPED_TABLES)


@pytest.mark.parametrize("table", ORG_SCOPED_TABLES)
async def test_insert_for_other_org_rejected_on_every_table(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, table: str
) -> None:
    """WITH CHECK rejects an INSERT carrying another org's id, on every table."""
    await set_context(app_conn, two_orgs.a)
    # The statement text comes from the fixed INSERT_FOR_OTHER_ORG map above.
    with pytest.raises(DBAPIError, match="row-level security"):
        await app_conn.execute(text(INSERT_FOR_OTHER_ORG[table]), other_org_params(two_orgs))


@pytest.mark.parametrize("table", WRITABLE_TABLES)
async def test_update_other_org_row_affects_zero_rows_on_every_table(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, table: str
) -> None:
    """UPDATE of org B's row under org A's context matches nothing (including orgs)."""
    await set_context(app_conn, two_orgs.a)
    column = TENANT_COLUMN[table]
    # Table and column come from the fixed allowlists above, not from input.
    result = await app_conn.execute(
        text(f"UPDATE {table} SET {column} = {column} WHERE {column} = :b"), {"b": two_orgs.b}
    )
    assert result.rowcount == 0


@pytest.mark.parametrize("table", [t for t in WRITABLE_TABLES if t != "orgs"])
async def test_update_cannot_move_own_row_to_other_org_on_every_table(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, table: str
) -> None:
    """WITH CHECK blocks rewriting org_id of org A's row to org B, on every tenant table."""
    await set_context(app_conn, two_orgs.a)
    with pytest.raises(DBAPIError, match="row-level security"):
        # Table name comes from the fixed allowlist above.
        await app_conn.execute(
            text(f"UPDATE {table} SET org_id = :b WHERE org_id = :a"),
            {"a": two_orgs.a, "b": two_orgs.b},
        )


async def test_orgs_own_row_updatable_but_not_the_other(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """For orgs: renaming org A succeeds, renaming org B affects zero rows."""
    await set_context(app_conn, two_orgs.a)
    own = await app_conn.execute(
        text("UPDATE orgs SET name = 'renamed' WHERE id = :a"), {"a": two_orgs.a}
    )
    other = await app_conn.execute(
        text("UPDATE orgs SET name = 'hacked' WHERE id = :b"), {"b": two_orgs.b}
    )
    assert (own.rowcount, other.rowcount) == (1, 0)


# Updatable but never deletable by the app role (see test_app_role_cannot_delete_jobs and
# test_app_role_cannot_delete_notifications).
NO_DELETE_TABLES = {"background_jobs", "notifications"}


@pytest.mark.parametrize("table", [t for t in WRITABLE_TABLES if t not in NO_DELETE_TABLES])
async def test_delete_other_org_row_affects_zero_rows_on_every_table(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, table: str
) -> None:
    """DELETE of org B's row under org A's context removes nothing, on every table."""
    await set_context(app_conn, two_orgs.a)
    column = TENANT_COLUMN[table]
    # Table and column come from the fixed allowlists above, not from input.
    result = await app_conn.execute(
        text(f"DELETE FROM {table} WHERE {column} = :b"), {"b": two_orgs.b}
    )
    assert result.rowcount == 0


@pytest.mark.parametrize(
    "statement", ["UPDATE audit_log SET action = 'x'", "DELETE FROM audit_log"]
)
async def test_audit_log_other_org_writes_are_permission_denied(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, statement: str
) -> None:
    """audit_log is append-only for the app role, even against another org's row."""
    await set_context(app_conn, two_orgs.a)
    with pytest.raises(DBAPIError, match="permission denied"):
        await app_conn.execute(text(f"{statement} WHERE org_id = :b"), {"b": two_orgs.b})


async def test_no_context_sees_nothing(app_conn: AsyncConnection, two_orgs: TwoOrgs) -> None:
    """Without app.org_id every org-scoped table is empty (fail closed)."""
    for table in ORG_SCOPED_TABLES:
        # Table names come from the fixed allowlist above.
        count = (await app_conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar()
        assert count == 0, table


async def test_empty_context_sees_nothing(app_conn: AsyncConnection, two_orgs: TwoOrgs) -> None:
    """An empty-string context (left after a transaction ends) fails closed, not with an error."""
    await app_conn.execute(text("SELECT set_config('app.org_id', '', true)"))
    assert (await app_conn.execute(text("SELECT count(*) FROM users"))).scalar() == 0


async def test_app_role_cannot_bypass_rls(app_conn: AsyncConnection) -> None:
    """The app role has neither BYPASSRLS nor superuser rights."""
    row = (
        await app_conn.execute(
            text("SELECT rolbypassrls, rolsuper FROM pg_roles WHERE rolname = current_user")
        )
    ).one()
    assert row.rolbypassrls is False
    assert row.rolsuper is False


async def test_audit_log_is_append_only(app_conn: AsyncConnection, two_orgs: TwoOrgs) -> None:
    """The app role can read and insert but not UPDATE audit_log."""
    await set_context(app_conn, two_orgs.a)
    with pytest.raises(DBAPIError, match="permission denied"):
        await app_conn.execute(text("UPDATE audit_log SET action = 'x'"))


async def test_audit_log_rejects_delete(app_conn: AsyncConnection, two_orgs: TwoOrgs) -> None:
    """The app role cannot DELETE from audit_log."""
    await set_context(app_conn, two_orgs.a)
    with pytest.raises(DBAPIError, match="permission denied"):
        await app_conn.execute(text("DELETE FROM audit_log"))


async def test_auth_find_user_works_without_context(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """auth_find_user bypasses RLS narrowly and matches the username case-insensitively."""
    row = (await app_conn.execute(text("SELECT * FROM auth_find_user('A-OWNER')"))).one()
    assert row.org_id == two_orgs.a
    assert row.is_active is True
    # NULL means the password is not temporary.
    assert row.password_expires_at is None


async def test_auth_find_user_unknown_username_returns_nothing(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """An unknown username yields no row."""
    result = await app_conn.execute(text("SELECT * FROM auth_find_user('nobody')"))
    assert result.all() == []


async def test_auth_find_user_returns_inactive_users(
    app_conn: AsyncConnection, owner_engine: AsyncEngine, two_orgs: TwoOrgs
) -> None:
    """auth_find_user leaves the is_active decision to the service."""
    async with owner_engine.begin() as connection:
        await set_context(connection, two_orgs.a)
        await connection.execute(text("UPDATE users SET is_active = false"))
    row = (await app_conn.execute(text("SELECT * FROM auth_find_user('a-owner')"))).one()
    assert row.is_active is False


async def test_auth_resolve_session_works_without_context(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """A valid token resolves to its user and org without any org context."""
    row = (
        await app_conn.execute(
            text("SELECT * FROM auth_resolve_session(:token)"), {"token": two_orgs.token_hash_b}
        )
    ).one()
    assert row.org_id == two_orgs.b
    # A session made by a password alone carries no second-factor time.
    assert row.mfa_verified_at is None


async def test_auth_resolve_session_expired_returns_nothing(
    app_conn: AsyncConnection, owner_engine: AsyncEngine, two_orgs: TwoOrgs
) -> None:
    """An expired session does not resolve."""
    async with owner_engine.begin() as connection:
        await set_context(connection, two_orgs.a)
        await connection.execute(
            text("UPDATE sessions SET expires_at = now() - interval '1 second'")
        )
    result = await app_conn.execute(
        text("SELECT * FROM auth_resolve_session(:token)"), {"token": two_orgs.token_hash_a}
    )
    assert result.all() == []


async def test_auth_resolve_session_inactive_user_returns_nothing(
    app_conn: AsyncConnection, owner_engine: AsyncEngine, two_orgs: TwoOrgs
) -> None:
    """A session of a deactivated user does not resolve."""
    async with owner_engine.begin() as connection:
        await set_context(connection, two_orgs.a)
        await connection.execute(text("UPDATE users SET is_active = false"))
    result = await app_conn.execute(
        text("SELECT * FROM auth_resolve_session(:token)"), {"token": two_orgs.token_hash_a}
    )
    assert result.all() == []


async def test_auth_functions_are_not_executable_by_public(owner_conn: AsyncConnection) -> None:
    """Only openflow_app may execute the auth functions; they are owned by openflow_auth."""
    rows = (
        await owner_conn.execute(
            text(
                "SELECT p.proname, pg_get_userbyid(p.proowner) AS owner, p.prosecdef, "
                "has_function_privilege('public', p.oid, 'EXECUTE') AS public_exec, "
                "has_function_privilege('openflow_app', p.oid, 'EXECUTE') AS app_exec, p.proconfig "
                "FROM pg_proc p WHERE p.proname IN ('auth_find_user', 'auth_resolve_session', "
                "'auth_resolve_login_challenge')"
            )
        )
    ).all()
    assert len(rows) == 3
    # Each of the three functions must be definer-owned by the auth role and locked down.
    for row in rows:
        assert row.owner == "openflow_auth"
        assert row.prosecdef is True
        assert row.public_exec is False
        assert row.app_exec is True
        assert row.proconfig == ["search_path=public, pg_temp"]


# Cross-org references: RI checks bypass RLS, so composite FKs must reject them.
CROSS_ORG_INSERTS = {
    "sessions": (
        "INSERT INTO sessions (org_id, user_id, token_hash, expires_at) "
        "VALUES (:a, :user_b, 'cross-org-token', now() + interval '1 hour')"
    ),
    "user_roles_user": (
        "INSERT INTO user_roles (user_id, role_id, org_id) "
        "SELECT :user_b, id, :a FROM roles WHERE org_id = :a"
    ),
    "user_roles_role": (
        "INSERT INTO user_roles (user_id, role_id, org_id) "
        "SELECT id, :role_b, :a FROM users WHERE org_id = :a"
    ),
    "role_grants": (
        "INSERT INTO role_grants (role_id, org_id, permission_key, scope) "
        "VALUES (:role_b, :a, 'job.edit', 'all')"
    ),
    "audit_log": (
        "INSERT INTO audit_log (org_id, actor_id, action, entity_type) "
        "VALUES (:a, :user_b, 'x', 'org')"
    ),
    "login_challenges": (
        "INSERT INTO login_challenges (org_id, user_id, token_hash, purpose, expires_at) "
        "VALUES (:a, :user_b, 'cross-org-challenge', 'code', now() + interval '5 minutes')"
    ),
    "mfa_credentials": (
        "INSERT INTO mfa_credentials (org_id, user_id, secret, last_time_step) "
        "VALUES (:a, :user_b, 'cross-org-secret', 0)"
    ),
    "mfa_recovery_codes": (
        "INSERT INTO mfa_recovery_codes (org_id, user_id, code_hash) "
        "VALUES (:a, :user_b, 'cross-org-code')"
    ),
}


@pytest.mark.parametrize("case", list(CROSS_ORG_INSERTS))
async def test_cross_org_reference_rejected_by_foreign_key(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, case: str
) -> None:
    """Org A context cannot insert an own-org row that references an org B user or role."""
    await set_context(app_conn, two_orgs.a)
    params = {"a": two_orgs.a, "user_b": two_orgs.user_b, "role_b": two_orgs.role_b}
    # The statement text comes from the fixed CROSS_ORG_INSERTS map above.
    with pytest.raises(IntegrityError, match="foreign key"):
        await app_conn.execute(text(CROSS_ORG_INSERTS[case]), params)


async def test_auth_resolve_login_challenge_works_without_context(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """A live challenge resolves to its user, org and purpose without any org context."""
    row = (
        await app_conn.execute(
            text("SELECT * FROM auth_resolve_login_challenge(:token)"),
            {"token": two_orgs.token_hash_b + b"challenge"},
        )
    ).one()
    assert (row.user_id, row.org_id, row.purpose) == (two_orgs.user_b, two_orgs.b, "code")
    assert row.pending_secret is None


async def test_auth_resolve_login_challenge_expired_returns_nothing(
    app_conn: AsyncConnection, owner_engine: AsyncEngine, two_orgs: TwoOrgs
) -> None:
    """An expired challenge does not resolve."""
    async with owner_engine.begin() as connection:
        await set_context(connection, two_orgs.a)
        await connection.execute(
            text("UPDATE login_challenges SET expires_at = now() - interval '1 second'")
        )
    result = await app_conn.execute(
        text("SELECT * FROM auth_resolve_login_challenge(:token)"),
        {"token": two_orgs.token_hash_a + b"challenge"},
    )
    assert result.all() == []


async def test_auth_resolve_login_challenge_inactive_user_returns_nothing(
    app_conn: AsyncConnection, owner_engine: AsyncEngine, two_orgs: TwoOrgs
) -> None:
    """A challenge of a deactivated user does not resolve."""
    async with owner_engine.begin() as connection:
        await set_context(connection, two_orgs.a)
        await connection.execute(text("UPDATE users SET is_active = false"))
    result = await app_conn.execute(
        text("SELECT * FROM auth_resolve_login_challenge(:token)"),
        {"token": two_orgs.token_hash_a + b"challenge"},
    )
    assert result.all() == []


@pytest.mark.parametrize("table", ["mfa_credentials", "mfa_recovery_codes"])
async def test_app_role_deletes_mfa_records_of_its_own_org_only(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, table: str
) -> None:
    """An unfiltered DELETE empties the table for the own org and leaves the other org's rows."""
    await set_context(app_conn, two_orgs.a)
    # The table name comes from the parametrize list above.
    await app_conn.execute(text(f"DELETE FROM {table}"))
    assert (await app_conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0
    await set_context(app_conn, two_orgs.b)
    assert (await app_conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() > 0


@pytest.mark.parametrize(
    "assignment",
    [
        "pending_mfa_secret = 'x'",
        "pending_mfa_replaces = false",
        "pending_mfa_expires_at = now()",
        "pending_mfa_secret = 'x', pending_mfa_replaces = true",
    ],
)
async def test_pending_setup_is_complete_or_absent(
    app_conn: AsyncConnection, two_orgs: TwoOrgs, assignment: str
) -> None:
    """A session holds all three parts of a started MFA setup or none of them."""
    await set_context(app_conn, two_orgs.a)
    # The assignment comes from the parametrize list above.
    with pytest.raises(IntegrityError, match="sessions_pending_mfa_complete"):
        await app_conn.execute(text(f"UPDATE sessions SET {assignment}"))


async def test_login_challenge_secret_matches_purpose(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """A setup challenge needs a pending secret and a code challenge must not carry one."""
    await set_context(app_conn, two_orgs.a)
    await app_conn.execute(text("DELETE FROM login_challenges"))
    insert = text(
        "INSERT INTO login_challenges "
        "(org_id, user_id, token_hash, purpose, pending_secret, expires_at) "
        "VALUES (:org, :user, 'purpose-check', :purpose, :secret, now() + interval '5 minutes')"
    )
    base = {"org": two_orgs.a, "user": two_orgs.user_a}
    # Each mismatch is its own savepoint so one rejection does not abort the next.
    for purpose, secret in [("setup", None), ("code", b"x")]:
        with pytest.raises(IntegrityError, match="check constraint"):
            async with app_conn.begin_nested():
                await app_conn.execute(insert, base | {"purpose": purpose, "secret": secret})
    await app_conn.execute(insert, base | {"purpose": "setup", "secret": b"x"})
