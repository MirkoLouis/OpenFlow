"""Multi-factor sign-in: login challenges, TOTP credentials, recovery codes, verified sessions.

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

# Frozen copy of the tenant expression: this migration must not change if app code does.
ORG_CONTEXT_SQL = "NULLIF(current_setting('app.org_id', true), '')::uuid"

NEW_TABLES = ["login_challenges", "mfa_credentials", "mfa_recovery_codes"]

CREATE_TABLES = [
    # One open challenge per user (a second sign-in replaces it); only the token's hash is stored.
    """
    CREATE TABLE login_challenges (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        user_id uuid NOT NULL,
        token_hash bytea NOT NULL UNIQUE,
        purpose text NOT NULL,
        pending_secret bytea,
        created_at timestamptz NOT NULL DEFAULT now(),
        expires_at timestamptz NOT NULL,
        CONSTRAINT login_challenges_purpose_valid CHECK (purpose IN ('code', 'setup')),
        CONSTRAINT login_challenges_secret_matches_purpose
            CHECK ((purpose = 'setup') = (pending_secret IS NOT NULL)),
        UNIQUE (org_id, user_id),
        FOREIGN KEY (org_id, user_id) REFERENCES users (org_id, id)
    )
    """,
    # secret is the encrypted TOTP secret; last_time_step makes a time step usable only once.
    """
    CREATE TABLE mfa_credentials (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        user_id uuid NOT NULL,
        secret bytea NOT NULL,
        last_time_step bigint NOT NULL,
        failed_attempts int NOT NULL DEFAULT 0,
        locked_until timestamptz,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (org_id, user_id),
        FOREIGN KEY (org_id, user_id) REFERENCES users (org_id, id)
    )
    """,
    # code_hash is a hash of the normalized code; used_at marks a spent code.
    """
    CREATE TABLE mfa_recovery_codes (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        user_id uuid NOT NULL,
        code_hash bytea NOT NULL,
        used_at timestamptz,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (org_id, user_id, code_hash),
        FOREIGN KEY (org_id, user_id) REFERENCES users (org_id, id)
    )
    """,
]

# The UNIQUE (org_id, user_id ...) constraints lead with the FK columns, so every FK is indexed.
# Serves the cleanup of expired challenges.
CREATE_INDEXES = ["CREATE INDEX ix_login_challenges_expires_at ON login_challenges (expires_at)"]

NEW_SESSION_FUNCTION = """
    CREATE FUNCTION auth_resolve_session(p_token_hash bytea)
    RETURNS TABLE (user_id uuid, org_id uuid, mfa_verified_at timestamptz)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
        SELECT s.user_id, s.org_id, s.mfa_verified_at
        FROM public.sessions AS s
        JOIN public.users AS u ON u.id = s.user_id
        WHERE s.token_hash = p_token_hash
          AND s.expires_at > now()
          AND u.is_active
    $$
"""

# Frozen copy of the function from 0001, restored by downgrade.
OLD_SESSION_FUNCTION = """
    CREATE FUNCTION auth_resolve_session(p_token_hash bytea)
    RETURNS TABLE (user_id uuid, org_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
        SELECT s.user_id, s.org_id
        FROM public.sessions AS s
        JOIN public.users AS u ON u.id = s.user_id
        WHERE s.token_hash = p_token_hash
          AND s.expires_at > now()
          AND u.is_active
    $$
"""

CHALLENGE_FUNCTION = """
    CREATE FUNCTION auth_resolve_login_challenge(p_token_hash bytea)
    RETURNS TABLE (user_id uuid, org_id uuid, purpose text, pending_secret bytea)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
        SELECT c.user_id, c.org_id, c.purpose, c.pending_secret
        FROM public.login_challenges AS c
        JOIN public.users AS u ON u.id = c.user_id
        WHERE c.token_hash = p_token_hash
          AND c.expires_at > now()
          AND u.is_active
    $$
"""

SESSION_SIGNATURE = "auth_resolve_session(bytea)"
CHALLENGE_SIGNATURE = "auth_resolve_login_challenge(bytea)"


def rls_statements(table: str, column: str = "org_id") -> list[str]:
    """ENABLE/FORCE RLS and the org_isolation policy on `column` (fixed identifiers only)."""
    condition = f"{column} = {ORG_CONTEXT_SQL}"
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY org_isolation ON {table} USING ({condition}) WITH CHECK ({condition})",
    ]


def run_all(statements: list[str]) -> None:
    """Execute each SQL statement in order."""
    for statement in statements:
        op.execute(statement)


def install_auth_function(create_sql: str, signature: str) -> None:
    """Create a function, hand it to the auth role and lock execution to the app role."""
    op.execute(create_sql)
    # ALTER ... OWNER needs CREATE on the schema for the new owner; grant it only briefly.
    op.execute("GRANT CREATE ON SCHEMA public TO openflow_auth")
    op.execute(f"ALTER FUNCTION {signature} OWNER TO openflow_auth")
    op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO openflow_app")
    op.execute("REVOKE CREATE ON SCHEMA public FROM openflow_auth")


def upgrade() -> None:
    """Add the MFA tables and the verified-session column, then swap the auth functions."""
    op.execute("ALTER TABLE sessions ADD COLUMN mfa_verified_at timestamptz")
    run_all(CREATE_TABLES)
    run_all(CREATE_INDEXES)
    # Every new table gets the standard org_isolation policy.
    for table in NEW_TABLES:
        run_all(rls_statements(table))
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON login_challenges TO openflow_app")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON mfa_credentials, mfa_recovery_codes TO openflow_app"
    )
    # The auth role reads challenges for its new function and nothing else new.
    op.execute("GRANT SELECT ON login_challenges TO openflow_auth")
    # The return type changes, which CREATE OR REPLACE cannot do.
    op.execute(f"DROP FUNCTION {SESSION_SIGNATURE}")
    install_auth_function(NEW_SESSION_FUNCTION, SESSION_SIGNATURE)
    install_auth_function(CHALLENGE_FUNCTION, CHALLENGE_SIGNATURE)


def downgrade() -> None:
    """Restore the two-column session function and drop everything upgrade added."""
    op.execute(f"DROP FUNCTION {CHALLENGE_SIGNATURE}")
    op.execute(f"DROP FUNCTION {SESSION_SIGNATURE}")
    install_auth_function(OLD_SESSION_FUNCTION, SESSION_SIGNATURE)
    # Dropping a table takes its indexes, policy and grants with it.
    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE {table}")
    op.execute("ALTER TABLE sessions DROP COLUMN mfa_verified_at")
