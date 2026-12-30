"""MFA per user: the setting, the mark for the first owner's question and its sign-in step.

Existing users follow their roles, as before, and are never asked.

Revision ID: 0011
Revises: 0010
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

# FORCE RLS would hide the rows from the owner; the table is forced again before the commit.
DELETE_CHOICE_CHALLENGES = [
    "ALTER TABLE login_challenges NO FORCE ROW LEVEL SECURITY",
    "DELETE FROM login_challenges WHERE purpose = 'mfa_choice'",
    "ALTER TABLE login_challenges FORCE ROW LEVEL SECURITY",
]


def replace_purpose_check(purposes: str) -> None:
    """Swap the list of allowed login challenge purposes."""
    op.execute("ALTER TABLE login_challenges DROP CONSTRAINT login_challenges_purpose_valid")
    op.execute(
        "ALTER TABLE login_challenges ADD CONSTRAINT login_challenges_purpose_valid "
        f"CHECK (purpose IN ({purposes}))"
    )


def upgrade() -> None:
    """Add the setting, the mark and the "mfa_choice" challenge."""
    op.execute(
        "ALTER TABLE users ADD COLUMN mfa_policy text NOT NULL DEFAULT 'roles' "
        "CONSTRAINT users_mfa_policy_valid "
        "CHECK (mfa_policy IN ('roles', 'required', 'not_required'))"
    )
    op.execute("ALTER TABLE users ADD COLUMN mfa_choice_pending boolean NOT NULL DEFAULT false")
    replace_purpose_check("'code', 'setup', 'password', 'mfa_choice'")


def downgrade() -> None:
    """Remove what upgrade added; every user follows their roles again."""
    # An open question would violate the old check, so it goes first.
    for statement in DELETE_CHOICE_CHALLENGES:
        op.execute(statement)
    replace_purpose_check("'code', 'setup', 'password'")
    op.execute("ALTER TABLE users DROP COLUMN mfa_choice_pending")
    op.execute("ALTER TABLE users DROP COLUMN mfa_policy")
