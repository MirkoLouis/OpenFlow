"""Row level security: org A must never read, insert, update or delete org B's rows.

Everything here runs as the unprivileged app role with hand-written SQL, so a policy
or grant regression cannot be hidden by ORM behaviour.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

# Fixed allowlist of org-scoped tables (asserted equal to the database below).
ORG_SCOPED_TABLES = [
    "orgs",
    "users",
    "roles",
    "role_grants",
    "user_roles",
    "sessions",
    "audit_log",
]

SET_CONTEXT_SQL = text("SELECT set_config('app.org_id', :org_id, true)")


@dataclass
class TwoOrgs:
    """Identifiers of the two seeded orgs and their sessions."""

    a: UUID
    b: UUID
    token_hash_a: bytes
    token_hash_b: bytes
    user_b: UUID
    role_b: UUID


async def set_context(connection: AsyncConnection, org_id: UUID) -> None:
    """Bind app.org_id for the current transaction."""
    await connection.execute(SET_CONTEXT_SQL, {"org_id": str(org_id)})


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


@pytest_asyncio.fixture
async def owner_conn(
    owner_engine: AsyncEngine, migrated_db: None
) -> AsyncIterator[AsyncConnection]:
    """Owner connection inside a transaction that is rolled back at the end."""
    async with owner_engine.connect() as connection:
        transaction = await connection.begin()
        yield connection
        await transaction.rollback()


@pytest_asyncio.fixture
async def app_conn(app_engine: AsyncEngine, migrated_db: None) -> AsyncIterator[AsyncConnection]:
    """App-role connection inside a transaction that is rolled back at the end."""
    async with app_engine.connect() as connection:
        transaction = await connection.begin()
        yield connection
        await transaction.rollback()


async def seed_one_org(connection: AsyncConnection, slug: str) -> tuple[UUID, bytes, UUID, UUID]:
    """Seed one org and one row per org-scoped table inside the current transaction."""
    org_id = (await connection.execute(text("SELECT uuidv7()"))).scalar_one()
    await set_context(connection, org_id)
    params = {"org": org_id, "slug": slug, "token": slug.encode() * 4}
    await connection.execute(
        text("INSERT INTO orgs (id, name, slug) VALUES (:org, :slug, :slug)"), params
    )
    user_id = (
        await connection.execute(
            text(
                "INSERT INTO users (org_id, email, display_name, password_hash) "
                "VALUES (:org, :slug || '-owner@example.com', 'Owner', 'hash') RETURNING id"
            ),
            params,
        )
    ).scalar_one()
    role_id = (
        await connection.execute(
            text(
                "INSERT INTO roles (org_id, key, name) VALUES (:org, 'owner', 'Owner') RETURNING id"
            ),
            params,
        )
    ).scalar_one()
    params |= {"user": user_id, "role": role_id}
    await connection.execute(
        text(
            "INSERT INTO role_grants (role_id, org_id, permission_key, scope) "
            "VALUES (:role, :org, 'job.view', 'all')"
        ),
        params,
    )
    await connection.execute(
        text("INSERT INTO user_roles (user_id, role_id, org_id) VALUES (:user, :role, :org)"),
        params,
    )
    await connection.execute(
        text(
            "INSERT INTO sessions (org_id, user_id, token_hash, expires_at) "
            "VALUES (:org, :user, :token, now() + interval '1 hour')"
        ),
        params,
    )
    await connection.execute(
        text(
            "INSERT INTO audit_log (org_id, actor_id, action, entity_type) "
            "VALUES (:org, :user, 'seed', 'org')"
        ),
        params,
    )
    return org_id, params["token"], user_id, role_id


@pytest_asyncio.fixture
async def two_orgs(owner_engine: AsyncEngine, migrated_db: None) -> TwoOrgs:
    """Commit orgs A and B, each with one row in every org-scoped table."""
    async with owner_engine.begin() as connection:
        org_a, token_a, _, _ = await seed_one_org(connection, "a")
        org_b, token_b, user_b, role_b = await seed_one_org(connection, "b")
    return TwoOrgs(
        a=org_a, b=org_b, token_hash_a=token_a, token_hash_b=token_b, user_b=user_b, role_b=role_b
    )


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
    """auth_find_user bypasses RLS narrowly and matches the email case-insensitively."""
    row = (
        await app_conn.execute(text("SELECT * FROM auth_find_user('A-OWNER@example.com')"))
    ).one()
    assert row.org_id == two_orgs.a
    assert row.is_active is True


async def test_auth_find_user_unknown_email_returns_nothing(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """An unknown email yields no row."""
    result = await app_conn.execute(text("SELECT * FROM auth_find_user('nobody@example.com')"))
    assert result.all() == []


async def test_auth_find_user_returns_inactive_users(
    app_conn: AsyncConnection, owner_engine: AsyncEngine, two_orgs: TwoOrgs
) -> None:
    """auth_find_user leaves the is_active decision to the service."""
    async with owner_engine.begin() as connection:
        await set_context(connection, two_orgs.a)
        await connection.execute(text("UPDATE users SET is_active = false"))
    row = (
        await app_conn.execute(text("SELECT * FROM auth_find_user('a-owner@example.com')"))
    ).one()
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
                "FROM pg_proc p WHERE p.proname IN ('auth_find_user', 'auth_resolve_session')"
            )
        )
    ).all()
    assert len(rows) == 2
    # Each of the two functions must be definer-owned by the auth role and locked down.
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
