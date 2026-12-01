"""Engine schema: pipelines, forms, jobs, candidates, applications, transitions, submissions.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

# Frozen copy of the tenant expression: this migration must not change if app code does.
ORG_CONTEXT_SQL = "NULLIF(current_setting('app.org_id', true), '')::uuid"

# Created parents first; every table below carries org_id and the org_isolation policy.
NEW_TABLES = [
    "pipeline_templates",
    "pipeline_versions",
    "form_definitions",
    "jobs",
    "job_team",
    "candidates",
    "applications",
    "stage_transitions",
    "form_submissions",
]
# Tables the app role may fully modify; the others are append-only (SELECT, INSERT).
MUTABLE_TABLES = ["jobs", "job_team", "candidates", "applications", "form_submissions"]
APPEND_ONLY_TABLES = [
    "pipeline_templates",
    "pipeline_versions",
    "form_definitions",
    "stage_transitions",
]
# Tables whose rows may never change, not even for the owner role (trigger below).
IMMUTABLE_TABLES = ["pipeline_versions", "form_definitions"]

CREATE_TABLES = [
    """
    CREATE TABLE pipeline_templates (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        kind text NOT NULL,
        name text NOT NULL,
        is_builtin boolean NOT NULL DEFAULT false,
        source_template_version_id uuid,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT pipeline_templates_kind_valid
            CHECK (kind IN ('pipeline', 'stage', 'field_set')),
        UNIQUE (org_id, id)
    )
    """,
    """
    CREATE TABLE pipeline_versions (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        template_id uuid NOT NULL,
        version int NOT NULL,
        definition jsonb NOT NULL,
        published_at timestamptz NOT NULL DEFAULT now(),
        published_by uuid,
        CONSTRAINT pipeline_versions_version_positive CHECK (version >= 1),
        UNIQUE (template_id, version),
        UNIQUE (org_id, id),
        FOREIGN KEY (org_id, template_id) REFERENCES pipeline_templates (org_id, id),
        FOREIGN KEY (org_id, published_by) REFERENCES users (org_id, id)
    )
    """,
    # Templates and versions reference each other, so this FK is added after both exist.
    """
    ALTER TABLE pipeline_templates
        ADD CONSTRAINT pipeline_templates_source_version_fkey
        FOREIGN KEY (org_id, source_template_version_id) REFERENCES pipeline_versions (org_id, id)
    """,
    """
    CREATE TABLE form_definitions (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        pipeline_version_id uuid NOT NULL,
        key text NOT NULL,
        title text NOT NULL,
        json_schema jsonb NOT NULL,
        ui_schema jsonb NOT NULL,
        UNIQUE (pipeline_version_id, key),
        UNIQUE (org_id, id),
        FOREIGN KEY (org_id, pipeline_version_id) REFERENCES pipeline_versions (org_id, id)
    )
    """,
    """
    CREATE TABLE jobs (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        title text NOT NULL,
        department text,
        location text,
        headcount int NOT NULL DEFAULT 1,
        status text NOT NULL DEFAULT 'draft',
        pipeline_version_id uuid NOT NULL,
        opens_at timestamptz,
        closes_at timestamptz,
        custom jsonb NOT NULL DEFAULT '{}'::jsonb,
        created_by uuid,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT jobs_headcount_positive CHECK (headcount > 0),
        CONSTRAINT jobs_status_valid CHECK (status IN ('draft', 'open', 'closed')),
        UNIQUE (org_id, id),
        FOREIGN KEY (org_id, pipeline_version_id) REFERENCES pipeline_versions (org_id, id),
        FOREIGN KEY (org_id, created_by) REFERENCES users (org_id, id)
    )
    """,
    """
    CREATE TABLE job_team (
        job_id uuid NOT NULL,
        user_id uuid NOT NULL,
        org_id uuid NOT NULL REFERENCES orgs (id),
        PRIMARY KEY (job_id, user_id),
        FOREIGN KEY (org_id, job_id) REFERENCES jobs (org_id, id),
        FOREIGN KEY (org_id, user_id) REFERENCES users (org_id, id)
    )
    """,
    """
    CREATE TABLE candidates (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        full_name text NOT NULL,
        email citext,
        phone text,
        custom jsonb NOT NULL DEFAULT '{}'::jsonb,
        created_by uuid,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (org_id, id),
        FOREIGN KEY (org_id, created_by) REFERENCES users (org_id, id)
    )
    """,
    """
    CREATE TABLE applications (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        job_id uuid NOT NULL,
        candidate_id uuid NOT NULL,
        pipeline_version_id uuid NOT NULL,
        current_stage_key text NOT NULL,
        version int NOT NULL DEFAULT 1,
        created_by uuid,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT applications_version_positive CHECK (version >= 1),
        UNIQUE (job_id, candidate_id),
        UNIQUE (org_id, id),
        FOREIGN KEY (org_id, job_id) REFERENCES jobs (org_id, id),
        FOREIGN KEY (org_id, candidate_id) REFERENCES candidates (org_id, id),
        FOREIGN KEY (org_id, pipeline_version_id) REFERENCES pipeline_versions (org_id, id),
        FOREIGN KEY (org_id, created_by) REFERENCES users (org_id, id)
    )
    """,
    """
    CREATE TABLE stage_transitions (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        application_id uuid NOT NULL,
        from_stage text,
        to_stage text NOT NULL,
        actor_id uuid,
        reason text,
        gate_overridden boolean NOT NULL DEFAULT false,
        at timestamptz NOT NULL DEFAULT now(),
        FOREIGN KEY (org_id, application_id) REFERENCES applications (org_id, id),
        FOREIGN KEY (org_id, actor_id) REFERENCES users (org_id, id)
    )
    """,
    """
    CREATE TABLE form_submissions (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        application_id uuid NOT NULL,
        stage_key text NOT NULL,
        form_definition_id uuid NOT NULL,
        evaluator_id uuid NOT NULL,
        data jsonb NOT NULL,
        submitted_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (application_id, stage_key, evaluator_id),
        FOREIGN KEY (org_id, application_id) REFERENCES applications (org_id, id),
        FOREIGN KEY (org_id, form_definition_id) REFERENCES form_definitions (org_id, id),
        FOREIGN KEY (org_id, evaluator_id) REFERENCES users (org_id, id)
    )
    """,
]

# Every foreign key gets an index led by its referencing columns (org_id first).
CREATE_INDEXES = [
    "CREATE INDEX ix_pipeline_templates_org_source ON pipeline_templates "
    "(org_id, source_template_version_id)",
    "CREATE INDEX ix_pipeline_versions_org_template ON pipeline_versions (org_id, template_id)",
    "CREATE INDEX ix_pipeline_versions_org_published_by ON pipeline_versions "
    "(org_id, published_by)",
    "CREATE INDEX ix_form_definitions_org_version ON form_definitions "
    "(org_id, pipeline_version_id)",
    "CREATE INDEX ix_jobs_org_version ON jobs (org_id, pipeline_version_id)",
    "CREATE INDEX ix_jobs_org_created_by ON jobs (org_id, created_by)",
    "CREATE INDEX ix_job_team_org_job ON job_team (org_id, job_id)",
    "CREATE INDEX ix_job_team_org_user ON job_team (org_id, user_id)",
    "CREATE INDEX ix_candidates_org_created_by ON candidates (org_id, created_by)",
    "CREATE UNIQUE INDEX ux_candidates_org_email ON candidates (org_id, lower(email::text)) "
    "WHERE email IS NOT NULL",
    "CREATE INDEX ix_applications_org_job ON applications (org_id, job_id)",
    "CREATE INDEX ix_applications_org_candidate ON applications (org_id, candidate_id)",
    "CREATE INDEX ix_applications_org_version ON applications (org_id, pipeline_version_id)",
    "CREATE INDEX ix_applications_org_created_by ON applications (org_id, created_by)",
    "CREATE INDEX ix_applications_job_stage ON applications (job_id, current_stage_key)",
    "CREATE INDEX ix_stage_transitions_org_application ON stage_transitions "
    "(org_id, application_id)",
    "CREATE INDEX ix_stage_transitions_org_actor ON stage_transitions (org_id, actor_id)",
    "CREATE INDEX ix_stage_transitions_application_at ON stage_transitions (application_id, at)",
    "CREATE INDEX ix_form_submissions_org_application ON form_submissions (org_id, application_id)",
    "CREATE INDEX ix_form_submissions_org_form ON form_submissions (org_id, form_definition_id)",
    "CREATE INDEX ix_form_submissions_org_evaluator ON form_submissions (org_id, evaluator_id)",
    "CREATE INDEX ix_form_submissions_data ON form_submissions USING gin (data)",
]

# Raises for every role (owner included) because triggers fire regardless of privileges.
CREATE_FORBID_MUTATION = """
    CREATE FUNCTION forbid_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
    BEGIN
        RAISE EXCEPTION 'immutable_row: % rows are append-only', TG_TABLE_NAME
            USING ERRCODE = 'restrict_violation';
    END
    $$
"""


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
    """Create the engine tables, indexes, RLS policies, grants and the immutability trigger."""
    run_all(CREATE_TABLES)
    run_all(CREATE_INDEXES)

    # RLS: standard org_isolation policy on every new table.
    for table in NEW_TABLES:
        run_all(rls_statements(table))

    # Grants for the app role: DML on working data, append-only on history and versions.
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(MUTABLE_TABLES)} TO openflow_app"
    )
    op.execute(f"GRANT SELECT, INSERT ON {', '.join(APPEND_ONLY_TABLES)} TO openflow_app")

    # Published versions and their forms are immutable for every role.
    op.execute(CREATE_FORBID_MUTATION)
    for table in IMMUTABLE_TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_mutation()"
        )
        # TRUNCATE skips row-level triggers, so it needs its own statement-level trigger.
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation()"
        )


def downgrade() -> None:
    """Drop everything this revision created (children before parents)."""
    # Break the templates <-> versions cycle before dropping either table.
    op.execute(
        "ALTER TABLE pipeline_templates DROP CONSTRAINT pipeline_templates_source_version_fkey"
    )
    # Dropping a table drops its triggers, indexes, policies and grants.
    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION forbid_mutation()")
