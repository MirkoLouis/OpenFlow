"""Users: temporary passwords, their sign-in step and the permission to see the user list.

Existing roles that can invite, deactivate or manage roles get the new user.view.

Revision ID: 0010
Revises: 0009
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def without_forced_rls(table: str, statement: str) -> list[str]:
    """Wrap a statement that must reach every organization's rows (fixed identifiers only).

    FORCE RLS would hide them from the owner; DDL is transactional, so the table is forced
    again before the migration commits.
    """
    return [
        f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY",
        statement,
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
    ]


BACKFILL_USER_VIEW = without_forced_rls(
    "role_grants",
    "INSERT INTO role_grants (role_id, org_id, permission_key, scope) "
    "SELECT DISTINCT role_id, org_id, 'user.view', 'all' FROM role_grants "
    "WHERE permission_key IN ('user.invite', 'user.deactivate', 'role.manage') "
    "ON CONFLICT DO NOTHING",
)
DELETE_USER_VIEW = without_forced_rls(
    "role_grants", "DELETE FROM role_grants WHERE permission_key = 'user.view'"
)
DELETE_PASSWORD_CHALLENGES = without_forced_rls(
    "login_challenges", "DELETE FROM login_challenges WHERE purpose = 'password'"
)

FIND_USER_SIGNATURE = "auth_find_user(citext)"
FIND_USER_WITH_EXPIRY = """
    CREATE FUNCTION auth_find_user(p_username citext)
    RETURNS TABLE (
        id uuid, org_id uuid, password_hash text, is_active boolean,
        password_expires_at timestamptz
    )
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
        SELECT u.id, u.org_id, u.password_hash, u.is_active, u.password_expires_at
        FROM public.users AS u
        WHERE u.username = p_username
    $$
"""
FIND_USER_WITHOUT_EXPIRY = """
    CREATE FUNCTION auth_find_user(p_username citext)
    RETURNS TABLE (id uuid, org_id uuid, password_hash text, is_active boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
        SELECT u.id, u.org_id, u.password_hash, u.is_active
        FROM public.users AS u
        WHERE u.username = p_username
    $$
"""


def run_all(statements: list[str]) -> None:
    """Execute each SQL statement in order."""
    for statement in statements:
        op.execute(statement)


def replace_find_user(create_sql: str) -> None:
    """Swap the sign-in lookup (a new return type needs DROP) and lock it down again."""
    op.execute(f"DROP FUNCTION {FIND_USER_SIGNATURE}")
    op.execute(create_sql)
    # ALTER ... OWNER needs CREATE on the schema for the new owner; grant it only briefly.
    op.execute("GRANT CREATE ON SCHEMA public TO openflow_auth")
    op.execute(f"ALTER FUNCTION {FIND_USER_SIGNATURE} OWNER TO openflow_auth")
    op.execute(f"REVOKE ALL ON FUNCTION {FIND_USER_SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FIND_USER_SIGNATURE} TO openflow_app")
    op.execute("REVOKE CREATE ON SCHEMA public FROM openflow_auth")


def replace_purpose_check(purposes: str) -> None:
    """Swap the list of allowed login challenge purposes."""
    op.execute("ALTER TABLE login_challenges DROP CONSTRAINT login_challenges_purpose_valid")
    op.execute(
        "ALTER TABLE login_challenges ADD CONSTRAINT login_challenges_purpose_valid "
        f"CHECK (purpose IN ({purposes}))"
    )


def upgrade() -> None:
    """Add the expiry, the "password" challenge and user.view."""
    # NULL means the password is not temporary, which holds for every existing user.
    op.execute("ALTER TABLE users ADD COLUMN password_expires_at timestamptz")
    replace_purpose_check("'code', 'setup', 'password'")
    replace_find_user(FIND_USER_WITH_EXPIRY)
    run_all(BACKFILL_USER_VIEW)


def downgrade() -> None:
    """Remove what upgrade added; a temporary password then stays valid as an ordinary one."""
    # Open password challenges would violate the old check, so they go first.
    run_all(DELETE_PASSWORD_CHALLENGES)
    replace_purpose_check("'code', 'setup'")
    replace_find_user(FIND_USER_WITHOUT_EXPIRY)
    run_all(DELETE_USER_VIEW)
    op.execute("ALTER TABLE users DROP COLUMN password_expires_at")
