"""Who a background notification reaches: active users, filtered by role and application scope."""

from collections.abc import Sequence
from itertools import batched
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core.authz import Principal, combine_grants
from openflow.core.cache import OrgCache
from openflow.models.application import Application
from openflow.repositories import roles as roles_repository
from openflow.services import scope

# Role changes made by another process are seen once the TTL passes.
CACHE_TTL_SECONDS = 60
PRINCIPALS_CACHE: OrgCache[tuple[Principal, ...]] = OrgCache(
    "notification_principals", maxsize=256, ttl=CACHE_TTL_SECONDS
)
# One entry per org, so the key inside the org is constant.
CACHE_KEY = "active"
# Postgres allows 1,664 columns per SELECT; in_application_scope uses one per principal.
SCOPE_BATCH_SIZE = 500


async def active_principals(session: AsyncSession, org_id: UUID) -> tuple[Principal, ...]:
    """Every active user of the org with roles and merged grants (cached for 60 seconds)."""

    async def load() -> tuple[Principal, ...]:
        """Build the principals from the stored roles and grants."""
        rows = await roles_repository.list_active_user_access(session, org_id)
        return tuple(
            Principal(row.user_id, org_id, frozenset(row.role_keys), combine_grants(row.grants))
            for row in rows
        )

    return await PRINCIPALS_CACHE.get_or_load(org_id, CACHE_KEY, load)


def invalidate(org_id: UUID) -> None:
    """Forget the org's users; call after writing its users, roles or role assignments."""
    PRINCIPALS_CACHE.invalidate(org_id)


async def in_application_scope(
    session: AsyncSession,
    principals: Sequence[Principal],
    permission: str,
    application_id: UUID,
) -> list[Principal]:
    """The principals whose scope for the permission covers the application."""
    covered: list[Principal] = []
    # One query per batch: a boolean column per principal, from the shared scope clause.
    for batch in batched(principals, SCOPE_BATCH_SIZE, strict=False):
        columns = [
            scope.application_scope_clause(principal, permission).label(f"in_scope_{index}")
            for index, principal in enumerate(batch)
        ]
        result = await session.execute(select(*columns).where(Application.id == application_id))
        row = result.one_or_none()
        # The application is missing or hidden by RLS: nobody is in scope.
        if row is None:
            return []
        covered.extend(
            principal for principal, in_scope in zip(batch, row, strict=True) if in_scope
        )
    return covered
