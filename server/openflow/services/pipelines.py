"""Pipeline versions: per-org seed install and cached loading of immutable versions."""

from collections import OrderedDict
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit
from openflow.core.errors import NotFound
from openflow.engine.definition import PipelineDefinition
from openflow.engine.forms import FormDefinitionDoc
from openflow.engine.seeds import load_seed_pipelines
from openflow.repositories import pipelines as pipelines_repository
from openflow.schemas.pipelines import FormOut, PipelineVersionOut

# Seeds are installed as version 1 of a built-in template.
SEED_VERSION = 1
VERSION_CACHE_MAXSIZE = 256


@dataclass(frozen=True)
class LoadedVersion:
    """A parsed pipeline version: definition, forms by key and form definition ids by key."""

    id: UUID
    definition: PipelineDefinition
    forms: dict[str, FormDefinitionDoc]
    form_ids: dict[str, UUID]


# LRU cache keyed by (org_id, version_id). Versions are immutable, so entries never go stale;
# the org in the key keeps entries apart even if an id were ever reused across orgs.
_version_cache: OrderedDict[tuple[UUID, UUID], LoadedVersion] = OrderedDict()


def clear_version_cache() -> None:
    """Empty the version cache (used by tests)."""
    _version_cache.clear()


def _cache_put(key: tuple[UUID, UUID], loaded: LoadedVersion) -> None:
    """Store an entry and evict the least recently used ones beyond the size limit."""
    _version_cache[key] = loaded
    _version_cache.move_to_end(key)
    # Evict from the old end until the cache fits.
    while len(_version_cache) > VERSION_CACHE_MAXSIZE:
        _version_cache.popitem(last=False)


async def _load_version(session: AsyncSession, version_id: UUID) -> LoadedVersion | None:
    """Read and parse a version and its forms from the database (None when not visible)."""
    row = await pipelines_repository.get_version_row(session, version_id)
    if row is None:
        return None
    form_rows = await pipelines_repository.list_forms(session, version_id)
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
        forms=forms,
        form_ids={form.key: form.id for form in form_rows},
    )


async def get_version(session: AsyncSession, version_id: UUID) -> LoadedVersion:
    """Load a pipeline version visible to the current org; raise NotFound otherwise.

    Every call first runs an RLS-filtered probe, so a cache entry is only served to a caller
    whose org can see the row; the cache then saves the JSON parsing and the forms query.
    """
    org_id = await pipelines_repository.find_version_org(session, version_id)
    # Not visible (missing or another org's): never answer from the cache.
    if org_id is None:
        raise NotFound("Pipeline version not found")
    key = (org_id, version_id)
    cached = _version_cache.get(key)
    # Cache hit: refresh recency and return.
    if cached is not None:
        _version_cache.move_to_end(key)
        return cached
    loaded = await _load_version(session, version_id)
    if loaded is None:
        raise NotFound("Pipeline version not found")
    _cache_put(key, loaded)
    return loaded


async def install_seed_pipelines(
    session: AsyncSession, org_id: UUID, actor_id: UUID | None
) -> dict[str, UUID]:
    """Install every shipped seed as a built-in template with version 1 and its forms.

    The tenant context must already be set to org_id. Definitions are re-validated against
    the org's actual role keys (SeedError on problems). One audit row is written per seed
    (action `pipeline.seed_install`) so each installed version is individually traceable.
    Returns seed slug -> pipeline version id.
    """
    role_keys = await pipelines_repository.list_role_keys(session)
    seeds = load_seed_pipelines(role_keys=role_keys)
    version_ids: dict[str, UUID] = {}
    # One template, one version and its forms per seed.
    for seed in seeds:
        template_id = await pipelines_repository.insert_template(
            session, org_id=org_id, kind="pipeline", name=seed.name, is_builtin=True
        )
        # by_alias keeps the JSON keys `in`/`not`; exclude_unset keeps explicit null operands.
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
