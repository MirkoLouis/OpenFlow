"""Authentication (session cookie -> Principal) and permission checks for routes."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import error_catalog
from openflow.core.db import DbSession, set_org_context
from openflow.core.errors import AppError
from openflow.core.logging import bind_org_id
from openflow.core.mfa_policy import MfaPolicy, requires_mfa
from openflow.core.permissions import REGISTRY, Scope
from openflow.core.security import SESSION_COOKIE, hash_token
from openflow.repositories import roles, sessions, users

# Higher rank means wider scope.
SCOPE_RANK: dict[str, int] = {"own": 0, "assigned": 1, "all": 2}


@dataclass(frozen=True)
class Principal:
    """The authenticated user with role keys and the effective scope of each granted key."""

    user_id: UUID
    org_id: UUID
    role_keys: frozenset[str]
    grants: Mapping[str, Scope]
    # load_principal reads it; the default is for principals that never sign in.
    mfa_policy: MfaPolicy = "roles"

    def has(self, key: str) -> bool:
        """Whether the key is granted at any scope."""
        return key in self.grants

    def scope(self, key: str) -> Scope | None:
        """The effective scope for the key, or None when not granted."""
        return self.grants.get(key)

    def requires_mfa(self) -> bool:
        """Whether this user must use a second factor (where the installation requires any)."""
        return requires_mfa(self.mfa_policy, self.grants)


def merge_widest_scope(current: str, candidate: str) -> Scope:
    """Return the wider of two scopes (all > assigned > own)."""
    widest = candidate if SCOPE_RANK[candidate] > SCOPE_RANK[current] else current
    return cast(Scope, widest)


def combine_grants(rows: list[tuple[str, str]]) -> dict[str, Scope]:
    """Fold (key, scope) rows from several roles into one scope per key, widest winning."""
    grants: dict[str, Scope] = {}
    # Keep the widest scope seen so far for each key.
    for permission_key, scope in rows:
        existing = grants.get(permission_key)
        grants[permission_key] = (
            cast(Scope, scope) if existing is None else merge_widest_scope(existing, scope)
        )
    return grants


def covers(holder: Mapping[str, Scope], grants: Mapping[str, Scope]) -> bool:
    """Whether the holder has every one of the grants, at the same or a wider scope."""
    return all(
        key in holder and SCOPE_RANK[holder[key]] >= SCOPE_RANK[scope]
        for key, scope in grants.items()
    )


def not_authenticated() -> AppError:
    """The single 401 used for every authentication failure (no detail leaks)."""
    return AppError(error_catalog.AUTH_NOT_AUTHENTICATED)


async def load_principal(session: AsyncSession, user_id: UUID, org_id: UUID) -> Principal:
    """Bind the tenant, then load the user's roles, merged grants and MFA setting."""
    await set_org_context(session, org_id)
    role_keys = await roles.load_role_keys(session, user_id)
    grant_rows = await roles.load_grants(session, user_id)
    mfa = await users.get_mfa_settings(session, user_id)
    return Principal(user_id, org_id, frozenset(role_keys), combine_grants(grant_rows), mfa.policy)


async def get_principal(request: Request, session: DbSession) -> Principal:
    """Resolve the session cookie into a Principal, bind the tenant and touch last_seen_at."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise not_authenticated()
    token_hash = hash_token(token)
    resolved = await sessions.resolve_session(session, token_hash)
    if resolved is None:
        raise not_authenticated()
    # Error logs of this request carry the caller's org.
    bind_org_id(request.scope, resolved.org_id)
    principal = await load_principal(session, resolved.user_id, resolved.org_id)
    # Grants and the MFA setting are read per request, so a change applies at once. A refused
    # session looks like none and is not touched.
    needs_second_factor = request.app.state.settings.mfa_required and principal.requires_mfa()
    if needs_second_factor and resolved.mfa_verified_at is None:
        raise not_authenticated()
    await sessions.touch_last_seen(session, token_hash)
    return principal


def require(key: str) -> Callable[..., Awaitable[Principal]]:
    """Dependency factory: authenticate, then demand the permission (any scope)."""
    # Fail at route definition time on a typo; explicit raise survives python -O.
    if key not in REGISTRY:
        raise AppError(error_catalog.AUTHZ_UNKNOWN_PERMISSION_KEY, f"unknown permission key: {key}")

    async def check_permission(
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> Principal:
        """Return the principal, or 403 missing_permission naming the key."""
        if not principal.has(key):
            raise AppError(error_catalog.AUTHZ_MISSING_PERMISSION, details={"permission": key})
        return principal

    check_permission.__openflow_permission__ = key  # pyright: ignore[reportFunctionMemberAccess]
    return check_permission


def authenticated() -> Callable[..., Awaitable[Principal]]:
    """Dependency: any logged-in user, no specific permission (e.g. /api/auth/me)."""

    async def check_authenticated(
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> Principal:
        """Return the principal; get_principal already rejected anonymous callers."""
        return principal

    # The coverage test accepts this pseudo-permission as a deliberate "login only" marker.
    check_authenticated.__openflow_permission__ = "authenticated"  # pyright: ignore[reportFunctionMemberAccess]
    return check_authenticated


def public_route() -> Callable[..., None]:
    """Dependency marking a route as intentionally unauthenticated (for the coverage test)."""

    def mark_public() -> None:
        """No-op; the marker attribute is what the coverage test looks for."""

    mark_public.__openflow_public__ = True  # pyright: ignore[reportFunctionMemberAccess]
    return mark_public
