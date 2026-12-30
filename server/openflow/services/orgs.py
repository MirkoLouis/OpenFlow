"""Org creation: the only way to bootstrap an org with its owner and preset roles."""

import re
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit, error_catalog
from openflow.core.db import set_org_context, violated_constraint
from openflow.core.errors import AppError
from openflow.core.security import PASSWORD_MIN_LENGTH, hash_password
from openflow.repositories import orgs as orgs_repository
from openflow.repositories import roles as roles_repository
from openflow.repositories import users as users_repository
from openflow.services.pipelines import install_seed_pipelines
from openflow.services.roles import OWNER_ROLE_KEY, create_preset_roles
from openflow.services.usernames import normalize_username

SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SLUG_MAX_LENGTH = 63

# Unique constraint name -> conflict spec; the global unique indexes ignore RLS.
UNIQUE_CONFLICTS = {
    "orgs_slug_key": error_catalog.ORG_SLUG_TAKEN,
    "users_username_key": error_catalog.USER_USERNAME_TAKEN,
}


@dataclass(frozen=True)
class CreatedOrg:
    """Identifiers of the freshly created org and its owner user."""

    org_id: UUID
    owner_user_id: UUID


def new_org_id() -> UUID:
    """Generate a time-ordered org id (UUIDv7, like the database default)."""
    return uuid.uuid7()


def require_password_length(password: str) -> None:
    """Raise org.password_too_short when the password is shorter than the minimum."""
    if len(password) < PASSWORD_MIN_LENGTH:
        raise AppError(
            error_catalog.ORG_PASSWORD_TOO_SHORT,
            f"Password must be at least {PASSWORD_MIN_LENGTH} characters",
        )


def require_valid_email(email: str | None) -> None:
    """Raise user.invalid_email for a given address without a name and a domain part."""
    if email is None:
        return
    # Postgres text cannot hold NUL.
    if "@" not in email.strip("@") or "\x00" in email:
        raise AppError(error_catalog.USER_INVALID_EMAIL)


def validate_org_input(name: str, slug: str, owner_email: str | None, owner_password: str) -> None:
    """Raise the matching error for a bad name, slug or contact email, then check the password."""
    if not name:
        raise AppError(error_catalog.ORG_INVALID_NAME)
    if len(slug) > SLUG_MAX_LENGTH or not SLUG_PATTERN.fullmatch(slug):
        raise AppError(error_catalog.ORG_INVALID_SLUG)
    require_valid_email(owner_email)
    require_password_length(owner_password)


@asynccontextmanager
async def unique_conflicts(session: AsyncSession) -> AsyncGenerator[None]:
    """Run writes in a SAVEPOINT and turn a taken slug or username into its conflict error.

    The savepoint leaves no partial rows and keeps the surrounding transaction usable.
    """
    try:
        async with session.begin_nested():
            yield
    except IntegrityError as error:
        spec = UNIQUE_CONFLICTS.get(violated_constraint(error) or "")
        if spec is None:
            raise
        raise AppError(spec) from error


async def insert_org_rows(
    session: AsyncSession,
    *,
    org_id: UUID,
    name: str,
    slug: str,
    owner_username: str,
    owner_email: str | None,
    owner_password: str,
    owner_display_name: str,
) -> UUID:
    """Insert org, presets, owner user, owner role assignment and audit row; returns user id."""
    await orgs_repository.insert_org(session, org_id=org_id, name=name, slug=slug)
    role_ids = await create_preset_roles(session, org_id)
    owner_user_id = await users_repository.insert_user(
        session,
        org_id=org_id,
        username=owner_username,
        email=owner_email,
        display_name=owner_display_name,
        password_hash=hash_password(owner_password),
        # Nobody else could decide it for them yet.
        ask_about_mfa=True,
    )
    # Built-in pipelines come after the presets: their role keys are validated against them.
    await install_seed_pipelines(session, org_id, owner_user_id)
    await roles_repository.assign_role(
        session, org_id=org_id, user_id=owner_user_id, role_id=role_ids[OWNER_ROLE_KEY]
    )
    # Audit actor is the new owner: the CLI has no other identity, and the FK needs a user.
    await audit.record(
        session,
        org_id=org_id,
        actor_id=owner_user_id,
        action="org.create",
        entity_type="org",
        entity_id=org_id,
        data={"slug": slug, "name": name},
    )
    return owner_user_id


async def create_org(
    session: AsyncSession,
    *,
    name: str,
    slug: str,
    owner_username: str,
    owner_password: str,
    owner_display_name: str,
    owner_email: str | None = None,
) -> CreatedOrg:
    """Create an org with preset roles and an owner in the caller's transaction.

    A duplicate slug or username leaves no partial rows even if the caller keeps using (and
    commits) the surrounding transaction.
    """
    name, slug = name.strip(), slug.strip()
    if owner_email is not None:
        owner_email = owner_email.strip()
    validate_org_input(name, slug, owner_email, owner_password)
    owner_username = normalize_username(owner_username)
    org_id = new_org_id()
    await set_org_context(session, org_id)
    async with unique_conflicts(session):
        owner_user_id = await insert_org_rows(
            session,
            org_id=org_id,
            name=name,
            slug=slug,
            owner_username=owner_username,
            owner_email=owner_email,
            owner_password=owner_password,
            owner_display_name=owner_display_name.strip() or owner_username.split("@")[0],
        )
    return CreatedOrg(org_id=org_id, owner_user_id=owner_user_id)
