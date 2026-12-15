"""Pipeline versions: per-org seed install and cached loading of immutable versions."""

import base64
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit, error_catalog
from openflow.core.cache import OrgCache
from openflow.core.errors import AppError
from openflow.engine.definition import PipelineDefinition
from openflow.engine.forms import FormDefinitionDoc
from openflow.engine.seeds import SeedError, SeedPipeline, load_seed_pipelines
from openflow.repositories import message_templates as templates_repository
from openflow.repositories import pipelines as pipelines_repository
from openflow.schemas.pipelines import FormOut, PipelineVersionOut

# Seeds are installed as version 1 of a built-in template.
SEED_VERSION = 1


@dataclass(frozen=True)
class LoadedVersion:
    """A parsed pipeline version: definition, forms by key and form definition ids by key."""

    id: UUID
    definition: PipelineDefinition
    forms: Mapping[str, FormDefinitionDoc]
    form_ids: Mapping[str, UUID]


# Versions are immutable, so entries never go stale. An entry is only served after an
# RLS-filtered probe confirms the caller's org can see that version, and only under the org
# that owns it (the cache is keyed by org).
VERSION_CACHE: OrgCache[LoadedVersion] = OrgCache("pipeline_versions", maxsize=256, ttl=None)


async def _load_version(
    session: AsyncSession, row: pipelines_repository.VersionRow
) -> LoadedVersion:
    """Parse a version row and read its forms; the result is read-only (safe to cache)."""
    form_rows = await pipelines_repository.list_forms(session, row.id)
    forms = {
        form.key: FormDefinitionDoc.model_validate(
            {
                "key": form.key,
                "title": form.title,
                "json_schema": form.json_schema,
                "ui_schema": form.ui_schema,
            }
        )
        for form in form_rows
    }
    return LoadedVersion(
        id=row.id,
        definition=PipelineDefinition.model_validate(row.definition),
        forms=MappingProxyType(forms),
        form_ids=MappingProxyType({form.key: form.id for form in form_rows}),
    )


async def get_version(session: AsyncSession, version_id: UUID) -> LoadedVersion:
    """Load a pipeline version visible to the current org; raise resource.not_found otherwise.

    A cheap RLS-filtered probe runs first; a cached entry is served only under the org the
    probe reports, so one org can never be handed another org's entry.
    """
    probed_org = await pipelines_repository.find_version_org(session, version_id)
    # Not visible (missing or another org's): nothing is cached.
    if probed_org is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND, "Pipeline version not found")
    cached = VERSION_CACHE.get(probed_org, version_id)
    # Hit: the entry belongs to the probed org.
    if cached is not None:
        return cached
    row = await pipelines_repository.get_version_row(session, version_id)
    # The row vanished between probe and read: treat as not found.
    if row is None:
        raise AppError(error_catalog.RESOURCE_NOT_FOUND, "Pipeline version not found")
    loaded = await _load_version(session, row)
    VERSION_CACHE.set(row.org_id, version_id, loaded)
    return loaded


def load_valid_seeds(role_keys: set[str]) -> list[SeedPipeline]:
    """Load the shipped seeds, converting the engine's SeedError into pipeline.seed_invalid."""
    try:
        return load_seed_pipelines(role_keys=role_keys)
    except SeedError as error:
        raise AppError(
            error_catalog.PIPELINE_SEED_INVALID, str(error), {"problems": error.problems}
        ) from error


async def install_seed_pipelines(
    session: AsyncSession, org_id: UUID, actor_id: UUID | None
) -> dict[str, UUID]:
    """Install every shipped seed as a built-in template: version 1, forms and templates.

    The tenant context must already be set to org_id. Definitions are re-validated against
    the org's actual role keys (pipeline.seed_invalid on problems). One audit row is written
    per seed (action `pipeline.seed_install`) so each installed version is individually traceable.
    Returns seed slug -> pipeline version id.
    """
    role_keys = await pipelines_repository.list_role_keys(session)
    seeds = load_valid_seeds(role_keys)
    version_ids: dict[str, UUID] = {}
    # One template, one version and its forms per seed.
    for seed in seeds:
        template_id = await pipelines_repository.insert_template(
            session, org_id=org_id, kind="pipeline", name=seed.name, is_builtin=True
        )
        # Definition: by_alias keeps the JSON keys `in`/`not`, and exclude_unset keeps explicit
        # null operands (set but None). UI schema: exclude_none drops unset widget options.
        version_id = await pipelines_repository.insert_version(
            session,
            org_id=org_id,
            template_id=template_id,
            version=SEED_VERSION,
            definition=seed.definition.model_dump(mode="json", by_alias=True, exclude_unset=True),
            published_by=actor_id,
        )
        for form in seed.forms.values():
            await pipelines_repository.insert_form_definition(
                session,
                org_id=org_id,
                pipeline_version_id=version_id,
                key=form.key,
                title=form.title,
                json_schema=form.json_schema,
                ui_schema={
                    field_key: field.model_dump(mode="json", exclude_none=True)
                    for field_key, field in form.ui_schema.items()
                },
            )
        # Email templates are pinned to the version so later seed edits never change it.
        for email in seed.emails.values():
            await templates_repository.insert_template(
                session,
                org_id=org_id,
                pipeline_version_id=version_id,
                key=email.key,
                kind="email",
                content={"subject": email.subject, "html": email.html, "text": email.text},
            )
        # Document templates are stored the same way: base64 DOCX bytes pinned to the version.
        for document in seed.documents.values():
            await templates_repository.insert_template(
                session,
                org_id=org_id,
                pipeline_version_id=version_id,
                key=document.key,
                kind="document",
                content={"docx_base64": base64.b64encode(document.docx).decode("ascii")},
            )
        await audit.record(
            session,
            org_id=org_id,
            actor_id=actor_id,
            action="pipeline.seed_install",
            entity_type="pipeline_version",
            entity_id=version_id,
            data={"slug": seed.slug, "template_id": str(template_id), "version": SEED_VERSION},
        )
        version_ids[seed.slug] = version_id
    return version_ids


async def get_version_view(session: AsyncSession, version_id: UUID) -> PipelineVersionOut:
    """The API view of a visible version: aliased definition JSON plus its forms by key."""
    loaded = await get_version(session, version_id)
    return PipelineVersionOut(
        id=loaded.id,
        # Same dump options as the seed install, so the JSON round-trips unchanged.
        definition=loaded.definition.model_dump(mode="json", by_alias=True, exclude_unset=True),
        forms=[
            FormOut(
                key=form.key,
                title=form.title,
                json_schema=form.json_schema,
                ui_schema={
                    field_key: field.model_dump(mode="json", exclude_none=True)
                    for field_key, field in form.ui_schema.items()
                },
            )
            for form in loaded.forms.values()
        ],
    )
