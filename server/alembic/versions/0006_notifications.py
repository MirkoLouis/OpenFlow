"""Notifications: in-app messages the worker writes for one user each.

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

# Frozen copy of the tenant expression: this migration must not change if app code does.
ORG_CONTEXT_SQL = "NULLIF(current_setting('app.org_id', true), '')::uuid"

CREATE_TABLES = [
    # UNIQUE (created_by_job_id, user_id) makes a job's effect exactly-once per recipient.
    """
    CREATE TABLE notifications (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        user_id uuid NOT NULL,
        kind text NOT NULL,
        title text NOT NULL,
        body text NOT NULL,
        link text NOT NULL,
        created_by_job_id uuid NOT NULL,
        read_at timestamptz,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT notifications_kind_valid CHECK (kind IN ('stage_entered', 'stage_reminder')),
        CONSTRAINT notifications_link_is_app_route
            CHECK (link LIKE '/%' AND link NOT LIKE '//%'),
        UNIQUE (created_by_job_id, user_id),
        UNIQUE (org_id, id),
        FOREIGN KEY (org_id, user_id) REFERENCES users (org_id, id),
        FOREIGN KEY (org_id, created_by_job_id) REFERENCES background_jobs (org_id, id)
    )
    """,
]

CREATE_INDEXES = [
    # Serves the newest-first list and the unread count of one user.
    "CREATE INDEX ix_notifications_org_user ON notifications (org_id, user_id, id DESC)",
    "CREATE INDEX ix_notifications_org_created_by_job ON notifications (org_id, created_by_job_id)",
]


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


def upgrade() -> None:
    """Create notifications with its indexes, RLS and grants (no DELETE for the app role)."""
    run_all(CREATE_TABLES)
    run_all(CREATE_INDEXES)
    run_all(rls_statements("notifications"))
    op.execute("GRANT SELECT, INSERT, UPDATE ON notifications TO openflow_app")


def downgrade() -> None:
    """Drop the table (its indexes, policy and grants go with it)."""
    op.execute("DROP TABLE notifications")
