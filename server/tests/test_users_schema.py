"""Temporary passwords and the user list permission: what migration 0010 changes."""

from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.conftest import TwoOrgs, load_migration, set_context

MIGRATION = "0010_users.py"
INSERT_CHALLENGE = text(
    "INSERT INTO login_challenges (org_id, user_id, token_hash, purpose, expires_at) "
    "VALUES (:org, :user, 'schema-check', :purpose, now() + interval '5 minutes')"
)


async def add_role(connection: AsyncConnection, key: str, permission: str) -> None:
    """Add a custom role with one grant to the org of the current context."""
    await connection.execute(
        text(
            "WITH role AS (INSERT INTO roles (org_id, key, name) "
            "VALUES (current_setting('app.org_id')::uuid, :key, :key) RETURNING id, org_id) "
            "INSERT INTO role_grants (role_id, org_id, permission_key, scope) "
            "SELECT id, org_id, :permission, 'own' FROM role"
        ),
        {"key": key, "permission": permission},
    )


async def run_statements(connection: AsyncConnection, statements: list[str]) -> None:
    """Run migration statements the way Alembic does: as the owner, without an org context."""
    await connection.execute(text("SELECT set_config('app.org_id', '', true)"))
    for statement in statements:
        await connection.execute(text(statement))


async def forced_tables(connection: AsyncConnection, *tables: str) -> set[str]:
    """Which of the tables still force row level security on their owner."""
    result = await connection.execute(
        text("SELECT relname FROM pg_class WHERE relname = ANY (:t) AND relforcerowsecurity"),
        {"t": list(tables)},
    )
    return {row.relname for row in result}


async def view_grants(connection: AsyncConnection) -> dict[str, str]:
    """role key -> scope of its user.view grant, in the org of the current context."""
    result = await connection.execute(
        text(
            "SELECT r.key, g.scope FROM role_grants g JOIN roles r ON r.id = g.role_id "
            "WHERE g.permission_key = 'user.view'"
        )
    )
    return {row.key: row.scope for row in result}


async def test_backfill_gives_user_view(owner_conn: AsyncConnection, two_orgs: TwoOrgs) -> None:
    """In every org, exactly the roles that may change users or roles get user.view at all."""
    roles = {
        "deactivator": "user.deactivate",
        "inviter": "user.invite",
        "manager": "role.manage",
        "reader": "job.view",
    }
    # The same custom roles in both organizations, inside a transaction that is rolled back.
    for org_id in (two_orgs.a, two_orgs.b):
        await set_context(owner_conn, org_id)
        for key, permission in roles.items():
            await add_role(owner_conn, key, permission)
    await run_statements(owner_conn, load_migration(MIGRATION).BACKFILL_USER_VIEW)
    assert await forced_tables(owner_conn, "roles", "role_grants") == {"roles", "role_grants"}
    for org_id in (two_orgs.a, two_orgs.b):
        await set_context(owner_conn, org_id)
        assert await view_grants(owner_conn) == dict.fromkeys(
            ("deactivator", "inviter", "manager"), "all"
        )


async def test_downgrade_statements_remove_password_challenges_and_grants(
    owner_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """The old purpose check only fits once every org's password challenge is gone."""
    migration = load_migration(MIGRATION)
    await set_context(owner_conn, two_orgs.b)
    await owner_conn.execute(text("UPDATE login_challenges SET purpose = 'password'"))
    await add_role(owner_conn, "viewing", "user.view")
    await run_statements(owner_conn, migration.DELETE_PASSWORD_CHALLENGES)
    await run_statements(owner_conn, migration.DELETE_USER_VIEW)
    tables = ("login_challenges", "role_grants")
    assert await forced_tables(owner_conn, *tables) == set(tables)
    count = text("SELECT count(*) FROM login_challenges")
    await set_context(owner_conn, two_orgs.b)
    assert await view_grants(owner_conn) == {}
    assert (await owner_conn.execute(count)).scalar_one() == 0
    # The other org's code challenge stays.
    await set_context(owner_conn, two_orgs.a)
    assert (await owner_conn.execute(count)).scalar_one() == 1


def test_migration_steps_run_the_statements(monkeypatch: pytest.MonkeyPatch) -> None:
    """upgrade backfills; downgrade deletes the challenges before anything else."""
    migration = load_migration(MIGRATION)
    executed: list[str] = []
    monkeypatch.setattr(migration, "op", SimpleNamespace(execute=executed.append))
    migration.upgrade()
    assert executed[-len(migration.BACKFILL_USER_VIEW) :] == migration.BACKFILL_USER_VIEW
    executed.clear()
    migration.downgrade()
    first = migration.DELETE_PASSWORD_CHALLENGES
    assert executed[: len(first)] == first
    assert set(migration.DELETE_USER_VIEW) <= set(executed)


async def test_password_challenge_needs_no_secret(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """The purpose "password" is stored without a pending secret."""
    await set_context(app_conn, two_orgs.a)
    await app_conn.execute(text("DELETE FROM login_challenges"))
    params = {"org": two_orgs.a, "user": two_orgs.user_a, "purpose": "password"}
    await app_conn.execute(INSERT_CHALLENGE, params)


async def test_unknown_challenge_purpose_rejected(
    app_conn: AsyncConnection, two_orgs: TwoOrgs
) -> None:
    """Any other purpose fails the check constraint."""
    await set_context(app_conn, two_orgs.a)
    await app_conn.execute(text("DELETE FROM login_challenges"))
    params = {"org": two_orgs.a, "user": two_orgs.user_a, "purpose": "reset"}
    with pytest.raises(IntegrityError, match="login_challenges_purpose_valid"):
        await app_conn.execute(INSERT_CHALLENGE, params)
