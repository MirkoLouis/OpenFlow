"""Transactional outbox: background_jobs, attempt log, claim/extend/release functions, grants.

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

# Frozen copy of the tenant expression: this migration must not change if app code does.
ORG_CONTEXT_SQL = "NULLIF(current_setting('app.org_id', true), '')::uuid"

NEW_TABLES = ["background_jobs", "background_job_attempts"]

# Frozen copy of the error recorded when a worker lets its lease run out (matches the
# background_job.lease_expired spec in core/error_catalog.py).
LEASE_EXPIRED_ERROR_SQL = (
    "jsonb_build_object("
    "'code', 'background_job.lease_expired', "
    "'kind', 'internal', "
    "'retryable', true, "
    "'message', 'The worker stopped before finishing the job', "
    "'details', '{}'::jsonb, "
    "'origin', jsonb_build_object('module', 'background_job', 'function', 'claim'))"
)

# The composite FK from background_jobs to stage_transitions needs this parent key.
ADD_TRANSITION_KEY = (
    "ALTER TABLE stage_transitions ADD CONSTRAINT stage_transitions_org_id_id_key "
    "UNIQUE (org_id, id)"
)

CREATE_TABLES = [
    """
    CREATE TABLE background_jobs (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        kind text NOT NULL,
        payload jsonb NOT NULL DEFAULT '{}'::jsonb,
        idempotency_key text NOT NULL,
        status text NOT NULL DEFAULT 'queued',
        attempts int NOT NULL DEFAULT 0,
        max_attempts int NOT NULL DEFAULT 6,
        run_at timestamptz NOT NULL DEFAULT now(),
        locked_until timestamptz,
        locked_by text,
        last_error jsonb,
        application_id uuid,
        source_transition_id uuid,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        finished_at timestamptz,
        CONSTRAINT background_jobs_kind_valid CHECK (
            kind IN (
                'send_email', 'generate_document', 'notify_role', 'remind_after_days',
                'test_noop'
            )
        ),
        CONSTRAINT background_jobs_status_valid CHECK (
            status IN ('queued', 'running', 'succeeded', 'dead', 'cancelled')
        ),
        CONSTRAINT background_jobs_attempts_nonnegative CHECK (attempts >= 0),
        CONSTRAINT background_jobs_max_attempts_positive CHECK (max_attempts > 0),
        CONSTRAINT background_jobs_running_has_owner
            CHECK ((status = 'running') = (locked_by IS NOT NULL)),
        UNIQUE (org_id, idempotency_key),
        UNIQUE (org_id, id),
        FOREIGN KEY (org_id, application_id) REFERENCES applications (org_id, id),
        FOREIGN KEY (org_id, source_transition_id) REFERENCES stage_transitions (org_id, id)
    )
    """,
    # No UNIQUE (job_id, attempt, outcome): a release decrements attempts, so the same
    # attempt number can be released more than once.
    """
    CREATE TABLE background_job_attempts (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES orgs (id),
        job_id uuid NOT NULL,
        attempt int NOT NULL,
        started_at timestamptz,
        finished_at timestamptz NOT NULL DEFAULT now(),
        outcome text NOT NULL,
        error jsonb,
        worker_id text,
        CONSTRAINT background_job_attempts_outcome_valid CHECK (
            outcome IN ('succeeded', 'failed', 'lease_expired', 'released')
        ),
        FOREIGN KEY (org_id, job_id) REFERENCES background_jobs (org_id, id)
    )
    """,
]

CREATE_INDEXES = [
    "CREATE INDEX ix_background_jobs_status_run_at ON background_jobs (status, run_at)",
    "CREATE INDEX ix_background_jobs_org_application ON background_jobs (org_id, application_id)",
    "CREATE INDEX ix_background_jobs_org_source_transition ON background_jobs "
    "(org_id, source_transition_id)",
    "CREATE INDEX ix_background_jobs_org_created_at ON background_jobs (org_id, created_at DESC)",
    "CREATE INDEX ix_background_job_attempts_org_job ON background_job_attempts (org_id, job_id)",
    "CREATE INDEX ix_background_job_attempts_job_attempt ON background_job_attempts "
    "(job_id, attempt)",
]

# Definer functions run as openflow_auth (BYPASSRLS) because the worker claims across orgs.
# `#variable_conflict use_column` makes column names win over the RETURNS TABLE names.
CREATE_FUNCTIONS = [
    f"""
    CREATE FUNCTION background_jobs_claim(
        p_worker text, p_kinds text[], p_limit int, p_lease interval
    )
    RETURNS TABLE (id uuid, org_id uuid)
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
    #variable_conflict use_column
    BEGIN
        -- (a) Expired leases that used up every attempt: dead-letter them.
        WITH exhausted AS (
            SELECT j.id, j.org_id, j.attempts, j.updated_at, j.locked_by
            FROM public.background_jobs AS j
            WHERE j.status = 'running' AND j.locked_until < now()
              AND j.attempts >= j.max_attempts
            FOR UPDATE SKIP LOCKED
        ),
        buried AS (
            UPDATE public.background_jobs AS b
            SET status = 'dead', finished_at = now(), updated_at = now(),
                last_error = {LEASE_EXPIRED_ERROR_SQL},
                locked_by = NULL, locked_until = NULL
            FROM exhausted AS e
            WHERE b.id = e.id
            RETURNING e.id, e.org_id, e.attempts, e.updated_at, e.locked_by
        )
        INSERT INTO public.background_job_attempts
            (org_id, job_id, attempt, started_at, finished_at, outcome, error, worker_id)
        SELECT d.org_id, d.id, d.attempts, d.updated_at, now(), 'lease_expired',
               {LEASE_EXPIRED_ERROR_SQL}, d.locked_by
        FROM buried AS d;

        -- (b)+(c) Pick due rows (queued, or running with an expired lease), log the
        -- expired attempts, then lease the picked rows to this worker.
        RETURN QUERY
        WITH picked AS (
            SELECT j.id, j.org_id, j.status, j.attempts, j.updated_at, j.locked_by
            FROM public.background_jobs AS j
            WHERE j.kind = ANY (p_kinds)
              AND (
                  (j.status = 'queued' AND j.run_at <= now())
                  OR (j.status = 'running' AND j.locked_until < now()
                      AND j.attempts < j.max_attempts)
              )
            ORDER BY j.run_at
            FOR UPDATE SKIP LOCKED
            LIMIT p_limit
        ),
        expired AS (
            INSERT INTO public.background_job_attempts
                (org_id, job_id, attempt, started_at, finished_at, outcome, error, worker_id)
            SELECT p.org_id, p.id, p.attempts, p.updated_at, now(), 'lease_expired',
                   {LEASE_EXPIRED_ERROR_SQL}, p.locked_by
            FROM picked AS p
            WHERE p.status = 'running'
        ),
        claimed AS (
            UPDATE public.background_jobs AS b
            SET status = 'running', locked_by = p_worker,
                locked_until = now() + p_lease,
                attempts = b.attempts + 1, updated_at = now()
            FROM picked AS p
            WHERE b.id = p.id
            RETURNING b.id, b.org_id
        )
        SELECT c.id, c.org_id FROM claimed AS c;
    END
    $$
    """,
    # Leaves updated_at alone: the claim sets it and the worker reads it as the attempt start.
    """
    CREATE FUNCTION background_jobs_extend_lease(
        p_worker text, p_job_ids uuid[], p_lease interval
    )
    RETURNS SETOF uuid
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
    BEGIN
        RETURN QUERY
        UPDATE public.background_jobs AS b
        SET locked_until = now() + p_lease
        WHERE b.id = ANY (p_job_ids) AND b.status = 'running' AND b.locked_by = p_worker
        RETURNING b.id;
    END
    $$
    """,
    """
    CREATE FUNCTION background_jobs_release(p_worker text, p_job_ids uuid[])
    RETURNS SETOF uuid
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
    BEGIN
        RETURN QUERY
        WITH mine AS (
            SELECT j.id, j.org_id, j.attempts, j.updated_at, j.locked_by
            FROM public.background_jobs AS j
            WHERE j.id = ANY (p_job_ids) AND j.status = 'running' AND j.locked_by = p_worker
            FOR UPDATE
        ),
        freed AS (
            UPDATE public.background_jobs AS b
            SET status = 'queued', run_at = now(), attempts = b.attempts - 1,
                locked_by = NULL, locked_until = NULL, updated_at = now()
            FROM mine AS m
            WHERE b.id = m.id
            RETURNING b.id
        ),
        logged AS (
            INSERT INTO public.background_job_attempts
                (org_id, job_id, attempt, started_at, finished_at, outcome, worker_id)
            SELECT m.org_id, m.id, m.attempts, m.updated_at, now(), 'released', m.locked_by
            FROM mine AS m
        )
        SELECT f.id FROM freed AS f;
    END
    $$
    """,
]

FUNCTION_SIGNATURES = [
    "background_jobs_claim(text, text[], int, interval)",
    "background_jobs_extend_lease(text, uuid[], interval)",
    "background_jobs_release(text, uuid[])",
]

# Grants the permission keys to roles that already exist (new orgs get them from the presets).
BACKFILL_JOBS_GRANTS_SQL = """
    INSERT INTO role_grants (role_id, org_id, permission_key, scope)
    SELECT r.id, r.org_id, k.permission_key, 'all'
    FROM roles AS r
    CROSS JOIN (VALUES ('jobs.view'), ('jobs.retry')) AS k (permission_key)
    WHERE r.key IN ('owner', 'hr_admin')
    ON CONFLICT DO NOTHING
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


def run_without_forced_rls(statement: str) -> None:
    """Run a statement over every org's roles: FORCE RLS would hide all rows from the owner.

    DDL is transactional, so the tables are re-forced before the migration commits.
    """
    for table in ("roles", "role_grants"):
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    for table in ("roles", "role_grants"):
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    """Create the outbox tables, RLS, grants, definer functions and the permission backfill."""
    op.execute(ADD_TRANSITION_KEY)
    run_all(CREATE_TABLES)
    run_all(CREATE_INDEXES)
    for table in NEW_TABLES:
        run_all(rls_statements(table))

    # The app role enqueues, reads and updates jobs (never deletes) and appends attempts.
    op.execute("GRANT SELECT, INSERT, UPDATE ON background_jobs TO openflow_app")
    op.execute("GRANT SELECT, INSERT ON background_job_attempts TO openflow_app")
    # The auth role (BYPASSRLS) backs the cross-org claim functions.
    op.execute("GRANT SELECT, UPDATE ON background_jobs TO openflow_auth")
    op.execute("GRANT INSERT ON background_job_attempts TO openflow_auth")

    run_all(CREATE_FUNCTIONS)
    # ALTER ... OWNER needs CREATE on the schema for the new owner; grant it only briefly.
    op.execute("GRANT CREATE ON SCHEMA public TO openflow_auth")
    for signature in FUNCTION_SIGNATURES:
        op.execute(f"ALTER FUNCTION {signature} OWNER TO openflow_auth")
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO openflow_app")
    op.execute("REVOKE CREATE ON SCHEMA public FROM openflow_auth")

    run_without_forced_rls(BACKFILL_JOBS_GRANTS_SQL)


def downgrade() -> None:
    """Drop everything this revision created, in reverse order."""
    run_without_forced_rls(
        "DELETE FROM role_grants WHERE permission_key IN ('jobs.view', 'jobs.retry')"
    )
    for signature in reversed(FUNCTION_SIGNATURES):
        op.execute(f"DROP FUNCTION {signature}")
    # Dropping a table drops its indexes, policies and grants; children first.
    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE {table}")
    op.execute("ALTER TABLE stage_transitions DROP CONSTRAINT stage_transitions_org_id_id_key")
