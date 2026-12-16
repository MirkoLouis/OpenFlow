"""Usernames: what people sign in with; the email address becomes optional contact information.

Existing users get their email address as username, so what they type does not change.

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

# FORCE RLS would hide every organization's rows from the migration role. DDL is transactional,
# so it is back in place before the migration commits.
BACKFILL_USERNAMES = [
    "ALTER TABLE users NO FORCE ROW LEVEL SECURITY",
    "UPDATE users SET username = email",
    "ALTER TABLE users FORCE ROW LEVEL SECURITY",
]
RESTORE_EMAILS = [
    "ALTER TABLE users NO FORCE ROW LEVEL SECURITY",
    "UPDATE users SET email = username",
    "ALTER TABLE users FORCE ROW LEVEL SECURITY",
]

FIND_USER_SIGNATURE = "auth_find_user(citext)"
FIND_USER_BY_USERNAME = """
    CREATE FUNCTION auth_find_user(p_username citext)
    RETURNS TABLE (id uuid, org_id uuid, password_hash text, is_active boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
        SELECT u.id, u.org_id, u.password_hash, u.is_active
        FROM public.users AS u
        WHERE u.username = p_username
    $$
"""
FIND_USER_BY_EMAIL = """
    CREATE FUNCTION auth_find_user(p_email citext)
    RETURNS TABLE (id uuid, org_id uuid, password_hash text, is_active boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
        SELECT u.id, u.org_id, u.password_hash, u.is_active
        FROM public.users AS u
        WHERE u.email = p_email
    $$
"""


def run_all(statements: list[str]) -> None:
    """Execute each SQL statement in order."""
    for statement in statements:
        op.execute(statement)


def replace_find_user(create_sql: str) -> None:
    """Swap the sign-in lookup (a new parameter name needs DROP) and lock it down again."""
    op.execute(f"DROP FUNCTION {FIND_USER_SIGNATURE}")
    op.execute(create_sql)
    # ALTER ... OWNER needs CREATE on the schema for the new owner; grant it only briefly.
    op.execute("GRANT CREATE ON SCHEMA public TO openflow_auth")
    op.execute(f"ALTER FUNCTION {FIND_USER_SIGNATURE} OWNER TO openflow_auth")
    op.execute(f"REVOKE ALL ON FUNCTION {FIND_USER_SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FIND_USER_SIGNATURE} TO openflow_app")
    op.execute("REVOKE CREATE ON SCHEMA public FROM openflow_auth")


def upgrade() -> None:
    """Add the unique username from the email address, then free the address of its old role."""
    op.execute("ALTER TABLE users ADD COLUMN username citext")
    run_all(BACKFILL_USERNAMES)
    op.execute("ALTER TABLE users ALTER COLUMN username SET NOT NULL")
    op.execute("ALTER TABLE users ADD CONSTRAINT users_username_key UNIQUE (username)")
    op.execute("ALTER TABLE users DROP CONSTRAINT users_email_key")
    op.execute("ALTER TABLE users ALTER COLUMN email DROP NOT NULL")
    replace_find_user(FIND_USER_BY_USERNAME)


def downgrade() -> None:
    """Sign in by email again: every address becomes the username, so nobody is locked out.

    Contact addresses that differ from the username are lost.
    """
    run_all(RESTORE_EMAILS)
    op.execute("ALTER TABLE users ALTER COLUMN email SET NOT NULL")
    op.execute("ALTER TABLE users ADD CONSTRAINT users_email_key UNIQUE (email)")
    replace_find_user(FIND_USER_BY_EMAIL)
    op.execute("ALTER TABLE users DROP COLUMN username")
