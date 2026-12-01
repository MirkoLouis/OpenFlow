"""Foundation schema: tenancy, users, roles, sessions, audit log, forced RLS, auth functions.

Revision ID: 0001
Revises:
"""

from alembic import op
from openflow.models.base import rls_sql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

# Tables with an org_id column and the standard org_isolation policy.
ORG_ID_TABLES = ["users", "roles", "role_grants", "user_roles", "sessions", "audit_log"]
# Tables the app role may fully modify; audit_log is append-only (SELECT, INSERT).
MUTABLE_TABLES = ["orgs", "users", "roles", "role_grants", "user_roles", "sessions"]

CREATE_TABLES = [
    """
    CREATE TABLE orgs (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        name text NOT NULL,
        slug text NOT NULL UNIQUE,
        created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE users (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        email citext NOT NULL UNIQUE,
        display_name text NOT NULL,
        password_hash text NOT NULL,
        is_active boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE roles (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        key text NOT NULL,
        name text NOT NULL,
        preset_key text,
        is_locked boolean NOT NULL DEFAULT false,
        UNIQUE (org_id, key)
    )
    """,
    """
    CREATE TABLE role_grants (
        role_id uuid NOT NULL REFERENCES roles (id),
        org_id uuid NOT NULL REFERENCES orgs (id),
        permission_key text NOT NULL,
        scope text NOT NULL,
        PRIMARY KEY (role_id, permission_key),
        CONSTRAINT scope_valid CHECK (scope IN ('all', 'assigned', 'own'))
    )
    """,
    """
    CREATE TABLE user_roles (
        user_id uuid NOT NULL REFERENCES users (id),
        role_id uuid NOT NULL REFERENCES roles (id),
        org_id uuid NOT NULL REFERENCES orgs (id),
        PRIMARY KEY (user_id, role_id)
    )
    """,
    """
    CREATE TABLE sessions (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        user_id uuid NOT NULL REFERENCES users (id),
        token_hash bytea NOT NULL UNIQUE,
        created_at timestamptz NOT NULL DEFAULT now(),
        expires_at timestamptz NOT NULL,
        last_seen_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE audit_log (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        actor_id uuid REFERENCES users (id),
        action text NOT NULL,
        entity_type text NOT NULL,
        entity_id uuid,
        data jsonb,
        at timestamptz NOT NULL DEFAULT now()
    )
    """,
]

# Every foreign key gets an index (primary keys already cover the leading column).
CREATE_INDEXES = [
    "CREATE INDEX ix_users_org_id ON users (org_id)",
    "CREATE INDEX ix_roles_org_id ON roles (org_id)",
    "CREATE INDEX ix_role_grants_org_id ON role_grants (org_id)",
    "CREATE INDEX ix_user_roles_role_id ON user_roles (role_id)",
    "CREATE INDEX ix_user_roles_org_id ON user_roles (org_id)",
    "CREATE INDEX ix_sessions_org_id ON sessions (org_id)",
    "CREATE INDEX ix_sessions_user_id ON sessions (user_id)",
    "CREATE INDEX ix_sessions_expires_at ON sessions (expires_at)",
    "CREATE INDEX ix_audit_log_org_id ON audit_log (org_id)",
    "CREATE INDEX ix_audit_log_actor_id ON audit_log (actor_id)",
]

# Auth functions run as openflow_auth (BYPASSRLS): FORCE RLS would otherwise hide every row
# from an owner-owned definer function when no org context is set.
CREATE_FUNCTIONS = [
    """
    CREATE FUNCTION auth_find_user(p_email citext)
    RETURNS TABLE (id uuid, org_id uuid, password_hash text, is_active boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
        SELECT u.id, u.org_id, u.password_hash, u.is_active
        FROM users AS u
        WHERE u.email = p_email
    $$
    """,
    """
    CREATE FUNCTION auth_resolve_session(p_token_hash bytea)
    RETURNS TABLE (user_id uuid, org_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
        SELECT s.user_id, s.org_id
        FROM sessions AS s
        JOIN users AS u ON u.id = s.user_id
        WHERE s.token_hash = p_token_hash
          AND s.expires_at > now()
          AND u.is_active
    $$
    """,
]

AUTH_FUNCTION_SIGNATURES = [
    "auth_find_user(citext)",
    "auth_resolve_session(bytea)",
]


def run_all(statements: list[str]) -> None:
    """Execute each SQL statement in order."""
    for statement in statements:
        op.execute(statement)


def upgrade() -> None:
    """Create tables, indexes, RLS policies, grants and the two auth functions."""
    run_all(CREATE_TABLES)
    run_all(CREATE_INDEXES)

    # RLS: standard policy on org_id, orgs is keyed on its own id.
    run_all(rls_sql("orgs", column="id"))
    for table in ORG_ID_TABLES:
        run_all(rls_sql(table))

    # Grants for the app role: DML everywhere, append-only audit log.
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(MUTABLE_TABLES)} TO openflow_app"
    )
    op.execute("GRANT SELECT, INSERT ON audit_log TO openflow_app")

    # Auth role: read-only on the two tables the functions query.
    op.execute("GRANT USAGE ON SCHEMA public TO openflow_auth")
    op.execute("GRANT SELECT ON users, sessions TO openflow_auth")

    run_all(CREATE_FUNCTIONS)
    # ALTER ... OWNER needs CREATE on the schema for the new owner; grant it only briefly.
    op.execute("GRANT CREATE ON SCHEMA public TO openflow_auth")
    for signature in AUTH_FUNCTION_SIGNATURES:
        op.execute(f"ALTER FUNCTION {signature} OWNER TO openflow_auth")
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO openflow_app")
    op.execute("REVOKE CREATE ON SCHEMA public FROM openflow_auth")


def downgrade() -> None:
    """Drop everything this revision created (children before parents)."""
    for signature in AUTH_FUNCTION_SIGNATURES:
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("REVOKE USAGE ON SCHEMA public FROM openflow_auth")
    for table in ["audit_log", "sessions", "user_roles", "role_grants", "roles", "users", "orgs"]:
        op.execute(f"DROP TABLE {table}")
