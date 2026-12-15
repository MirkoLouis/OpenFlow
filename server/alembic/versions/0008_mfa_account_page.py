"""Account page for multi-factor sign-in: a started setup waits on its session.

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

PENDING_COLUMNS = (
    "pending_mfa_secret",
    "pending_mfa_replaces",
    "pending_mfa_expires_at",
    "pending_mfa_failures",
)


def upgrade() -> None:
    """Add the pending setup to sessions and let the app role delete MFA rows."""
    # num_nulls keeps the three parts together: all set (a setup was started) or all NULL.
    op.execute(
        """
        ALTER TABLE sessions
            ADD COLUMN pending_mfa_secret bytea,
            ADD COLUMN pending_mfa_replaces boolean,
            ADD COLUMN pending_mfa_expires_at timestamptz,
            ADD COLUMN pending_mfa_failures int NOT NULL DEFAULT 0,
            ADD CONSTRAINT sessions_pending_mfa_complete CHECK (
                num_nulls(pending_mfa_secret, pending_mfa_replaces, pending_mfa_expires_at)
                IN (0, 3)
            )
        """
    )
    # Turning MFA off and creating new recovery codes delete the user's old rows.
    op.execute("GRANT DELETE ON mfa_credentials, mfa_recovery_codes TO openflow_app")


def downgrade() -> None:
    """Take the delete grant back and drop the pending setup columns."""
    op.execute("REVOKE DELETE ON mfa_credentials, mfa_recovery_codes FROM openflow_app")
    # The constraint goes first, since it spans three of the columns.
    op.execute("ALTER TABLE sessions DROP CONSTRAINT sessions_pending_mfa_complete")
    # Column names come from the fixed tuple above.
    for column in PENDING_COLUMNS:
        op.execute(f"ALTER TABLE sessions DROP COLUMN {column}")
