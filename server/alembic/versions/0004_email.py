"""Email: per-version message_templates, the mock delivery log and the acknowledgement backfill.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

# Frozen copy of the tenant expression: this migration must not change if app code does.
ORG_CONTEXT_SQL = "NULLIF(current_setting('app.org_id', true), '')::uuid"

NEW_TABLES = ["message_templates", "email_mock_deliveries"]

# Frozen copy of the acknowledgement seed email as shipped with this revision. It never reads
# the seed files, so later seed edits cannot change what this migration writes.
ACKNOWLEDGEMENT_SUBJECT = "We received your application for {{ job.title }}"
ACKNOWLEDGEMENT_HTML = (
    "<p>Dear {{ candidate.full_name }},</p>\n"
    "<p>{{ org.name }} has received your application for {{ job.title }}"
    "{% if job.department %} in {{ job.department }}{% endif %}.</p>\n"
    '<p>Your application is now in the "{{ stage.name }}" stage.</p>\n'
    "<p>Your reference number is {{ application.id }}.</p>\n"
    "<p>Thank you for your interest.</p>\n"
    "<p>{{ org.name }}</p>\n"
)
ACKNOWLEDGEMENT_TEXT = (
    "Dear {{ candidate.full_name }},\n"
    "\n"
    "{{ org.name }} has received your application for {{ job.title }}"
    "{% if job.department %} in {{ job.department }}{% endif %}.\n"
    "\n"
    'Your application is now in the "{{ stage.name }}" stage.\n'
    "\n"
    "Your reference number is {{ application.id }}.\n"
    "\n"
    "Thank you for your interest.\n"
    "\n"
    "{{ org.name }}\n"
)

CREATE_TABLES = [
    """
    CREATE TABLE message_templates (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        pipeline_version_id uuid NOT NULL,
        key text NOT NULL,
        kind text NOT NULL,
        content jsonb NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT message_templates_kind_valid CHECK (kind IN ('email', 'document')),
        UNIQUE (pipeline_version_id, kind, key),
        UNIQUE (org_id, id),
        FOREIGN KEY (org_id, pipeline_version_id) REFERENCES pipeline_versions (org_id, id)
    )
    """,
    # Holds no address and no body: dev/test proof that the mock provider accepted a message.
    # UNIQUE (org_id, idempotency_key) also serves as the index for the org_id FK.
    """
    CREATE TABLE email_mock_deliveries (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        idempotency_key text NOT NULL,
        message_id text NOT NULL,
        delivered_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (org_id, idempotency_key)
    )
    """,
]

CREATE_INDEXES = [
    "CREATE INDEX ix_message_templates_org_version ON message_templates "
    "(org_id, pipeline_version_id)",
]

# Adds the acknowledgement email to every existing version whose definition sends it.
BACKFILL_EMAIL_TEMPLATES_SQL = """
    INSERT INTO message_templates (org_id, pipeline_version_id, key, kind, content)
    SELECT v.org_id, v.id, 'acknowledgement', 'email',
           jsonb_build_object(
               'subject', CAST(:subject AS text),
               'html', CAST(:html AS text),
               'text', CAST(:body_text AS text)
           )
    FROM pipeline_versions AS v
    WHERE EXISTS (
        SELECT 1
        FROM jsonb_array_elements(v.definition -> 'stages') AS stage,
             jsonb_array_elements(COALESCE(stage -> 'on_enter', '[]'::jsonb)) AS action
        WHERE action ->> 'type' = 'send_email' AND action ->> 'template' = 'acknowledgement'
    )
    ON CONFLICT DO NOTHING
"""
BACKFILL_EMAIL_TEMPLATES_PARAMS = {
    "subject": ACKNOWLEDGEMENT_SUBJECT,
    "html": ACKNOWLEDGEMENT_HTML,
    "body_text": ACKNOWLEDGEMENT_TEXT,
}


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


def run_backfill_without_forced_rls() -> None:
    """Run the backfill over every org's versions: FORCE RLS would hide all rows from the owner.

    DDL is transactional, so the tables are re-forced before the migration commits.
    """
    for table in ("pipeline_versions", "message_templates"):
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(sa.text(BACKFILL_EMAIL_TEMPLATES_SQL).bindparams(**BACKFILL_EMAIL_TEMPLATES_PARAMS))
    for table in ("pipeline_versions", "message_templates"):
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    """Create the email tables, RLS, grants and immutability triggers, then backfill."""
    run_all(CREATE_TABLES)
    run_all(CREATE_INDEXES)
    for table in NEW_TABLES:
        run_all(rls_statements(table))

    # Both tables are append-only for the app role.
    op.execute("GRANT SELECT, INSERT ON message_templates, email_mock_deliveries TO openflow_app")

    # Templates are immutable for every role; forbid_mutation() comes from revision 0002.
    op.execute(
        "CREATE TRIGGER message_templates_immutable BEFORE UPDATE OR DELETE ON message_templates "
        "FOR EACH ROW EXECUTE FUNCTION forbid_mutation()"
    )
    # TRUNCATE skips row-level triggers, so it needs its own statement-level trigger.
    op.execute(
        "CREATE TRIGGER message_templates_no_truncate BEFORE TRUNCATE ON message_templates "
        "FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation()"
    )

    run_backfill_without_forced_rls()


def downgrade() -> None:
    """Drop both tables (their triggers, indexes, policies and grants go with them)."""
    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE {table}")
