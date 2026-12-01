"""Declarative base, shared column helpers and the row level security SQL helper."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, text
from sqlalchemy.orm import DeclarativeBase, MappedColumn, mapped_column

# Tenant expression; NULLIF turns the empty string left after a transaction ends into NULL
# (an empty string would raise on the uuid cast), so an unset context matches no rows.
ORG_CONTEXT_SQL = "NULLIF(current_setting('app.org_id', true), '')::uuid"


class Base(DeclarativeBase):
    """Base class for all ORM models."""


def uuid_primary_key() -> MappedColumn[UUID]:
    """Primary key column defaulting to a database-generated uuidv7."""
    return mapped_column(primary_key=True, server_default=text("uuidv7()"))


def created_at_column() -> MappedColumn[datetime]:
    """Timezone-aware creation timestamp defaulting to now()."""
    return mapped_column(DateTime(timezone=True), server_default=text("now()"))


def org_id_column() -> MappedColumn[UUID]:
    """Indexed tenant foreign key shared by every org-scoped table."""
    return mapped_column(ForeignKey("orgs.id"), index=True)


def rls_sql(table: str, column: str = "org_id") -> list[str]:
    """Statements that enable and force RLS with the org_isolation policy on `column`.

    `table` and `column` come from migration code (fixed identifiers), never from input.
    """
    condition = f"{column} = {ORG_CONTEXT_SQL}"
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY org_isolation ON {table} USING ({condition}) WITH CHECK ({condition})",
    ]
