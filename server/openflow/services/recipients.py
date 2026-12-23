"""Who a background notification reaches: active users, filtered by role and application scope."""

from collections.abc import Sequence
from itertools import batched
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core.authz import Principal, combine_grants
from openflow.models.application import Application
from openflow.repositories import roles as roles_repository
from openflow.services import scope

# Postgres allows 1,664 columns per SELECT; in_application_scope uses one per principal.
SCOPE_BATCH_SIZE = 500


async def active_principals(session: AsyncSession, org_id: UUID) -> tuple[Principal, ...]:
    """Every active user of the org with roles and merged grants.

    Never cached: access revoked by another process must apply to the next lookup.
    """
    rows = await roles_repository.list_user_access(session, org_id, active_only=True)
    return tuple(
        Principal(row.user_id, org_id, frozenset(row.role_keys), combine_grants(row.grants))
        for row in rows
    )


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
