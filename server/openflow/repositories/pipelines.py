"""Pipeline template, version and form definition queries (tenant context must be set)."""

import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class FormRow:
    """A stored form definition."""

    id: UUID
    key: str
    title: str
    json_schema: dict[str, Any]
    ui_schema: dict[str, Any]


@dataclass(frozen=True)
class VersionRow:
    """A stored pipeline version with its raw definition JSON."""

    id: UUID
    org_id: UUID
    definition: dict[str, Any]


async def list_role_keys(session: AsyncSession) -> set[str]:
    """Keys of every role visible in the current org."""
    result = await session.execute(text("SELECT key FROM roles"))
    return {row.key for row in result}


async def insert_template(
    session: AsyncSession, *, org_id: UUID, kind: str, name: str, is_builtin: bool
) -> UUID:
    """Insert a pipeline template and return its id."""
    result = await session.execute(
        text(
            "INSERT INTO pipeline_templates (org_id, kind, name, is_builtin) "
            "VALUES (:org_id, :kind, :name, :is_builtin) RETURNING id"
        ),
        {"org_id": org_id, "kind": kind, "name": name, "is_builtin": is_builtin},
    )
    return result.scalar_one()


async def insert_version(
    session: AsyncSession,
    *,
    org_id: UUID,
    template_id: UUID,
    version: int,
    definition: dict[str, Any],
    published_by: UUID | None,
) -> UUID:
    """Insert an immutable pipeline version and return its id."""
    result = await session.execute(
        text(
            "INSERT INTO pipeline_versions "
            "(org_id, template_id, version, definition, published_by) "
            "VALUES (:org_id, :template_id, :version, CAST(:definition AS jsonb), :published_by) "
            "RETURNING id"
        ),
        {
            "org_id": org_id,
            "template_id": template_id,
            "version": version,
            "definition": json.dumps(definition),
            "published_by": published_by,
        },
    )
    return result.scalar_one()


async def insert_form_definition(
    session: AsyncSession,
    *,
    org_id: UUID,
    pipeline_version_id: UUID,
    key: str,
    title: str,
    json_schema: dict[str, Any],
    ui_schema: dict[str, Any],
) -> UUID:
    """Insert an immutable form definition and return its id."""
    result = await session.execute(
        text(
            "INSERT INTO form_definitions "
            "(org_id, pipeline_version_id, key, title, json_schema, ui_schema) "
            "VALUES (:org_id, :pipeline_version_id, :key, :title, "
            "CAST(:json_schema AS jsonb), CAST(:ui_schema AS jsonb)) RETURNING id"
        ),
        {
            "org_id": org_id,
            "pipeline_version_id": pipeline_version_id,
            "key": key,
            "title": title,
            "json_schema": json.dumps(json_schema),
            "ui_schema": json.dumps(ui_schema),
        },
    )
    return result.scalar_one()


async def list_builtin_version_ids(session: AsyncSession) -> dict[str, UUID]:
    """Built-in template name -> id of its newest version, for the current org."""
    result = await session.execute(
        text(
            "SELECT DISTINCT ON (t.id) t.name, v.id FROM pipeline_templates t "
            "JOIN pipeline_versions v ON v.org_id = t.org_id AND v.template_id = t.id "
            "WHERE t.is_builtin ORDER BY t.id, v.version DESC"
        )
    )
    return {row.name: row.id for row in result}


async def find_version_org(session: AsyncSession, version_id: UUID) -> UUID | None:
    """Org id of the version if RLS makes it visible, else None (cheap visibility probe)."""
    result = await session.execute(
        text("SELECT org_id FROM pipeline_versions WHERE id = :version_id"),
        {"version_id": version_id},
    )
    return result.scalar_one_or_none()


async def get_version_row(session: AsyncSession, version_id: UUID) -> VersionRow | None:
    """Load a version with its definition JSON, or None when it is not visible."""
    result = await session.execute(
        text("SELECT id, org_id, definition FROM pipeline_versions WHERE id = :version_id"),
        {"version_id": version_id},
    )
    row = result.one_or_none()
    return None if row is None else VersionRow(row.id, row.org_id, row.definition)


async def list_forms(session: AsyncSession, version_id: UUID) -> list[FormRow]:
    """Every form definition of a version, ordered by key."""
    result = await session.execute(
        text(
            "SELECT id, key, title, json_schema, ui_schema FROM form_definitions "
            "WHERE pipeline_version_id = :version_id ORDER BY key"
        ),
        {"version_id": version_id},
    )
    return [FormRow(row.id, row.key, row.title, row.json_schema, row.ui_schema) for row in result]
