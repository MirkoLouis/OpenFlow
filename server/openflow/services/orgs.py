"""Org creation: the only way to bootstrap an org with its owner and preset roles."""

import re
import uuid
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit
from openflow.core.db import set_org_context, violated_constraint
from openflow.core.errors import Conflict, ValidationFailed
from openflow.core.security import hash_password
from openflow.repositories import orgs as orgs_repository
from openflow.repositories import roles as roles_repository
from openflow.repositories import users as users_repository
from openflow.services.pipelines import install_seed_pipelines
from openflow.services.roles import OWNER_ROLE_KEY, create_preset_roles

SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SLUG_MAX_LENGTH = 63
PASSWORD_MIN_LENGTH = 8

# Unique constraint name -> (conflict code, message); the global unique indexes ignore RLS.
UNIQUE_CONFLICTS = {
    "orgs_slug_key": ("slug_taken", "That organization slug is already taken"),
    "users_email_key": ("email_taken", "That email address is already registered"),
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
    """Raise ValidationFailed when the password is shorter than the minimum."""
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValidationFailed(f"Password must be at least {PASSWORD_MIN_LENGTH} characters")


def validate_org_input(name: str, slug: str, owner_email: str, owner_password: str) -> None:
    """Raise ValidationFailed for a bad name, slug, email or password."""
    if not name:
        raise ValidationFailed("Organization name must not be empty")
    if len(slug) > SLUG_MAX_LENGTH or not SLUG_PATTERN.fullmatch(slug):
        raise ValidationFailed(
            "Slug must be lowercase letters, digits and single hyphens (max 63 characters)"
        )
    if "@" not in owner_email.strip("@"):
        raise ValidationFailed("Owner email address is not valid")
    require_password_length(owner_password)


def conflict_for(error: IntegrityError) -> Conflict | None:
    """Map a unique-constraint violation to its Conflict, or None for other integrity errors."""
    known = UNIQUE_CONFLICTS.get(violated_constraint(error) or "")
    if known is None:
        return None
    code, message = known
    return Conflict(message, code=code)


async def insert_org_rows(
    session: AsyncSession,
    *,
    org_id: UUID,
    name: str,
    slug: str,
    owner_email: str,
    owner_password: str,
    owner_display_name: str,
) -> UUID:
    """Insert org, presets, owner user, owner role assignment and audit row; returns user id."""
    await orgs_repository.insert_org(session, org_id=org_id, name=name, slug=slug)
    role_ids = await create_preset_roles(session, org_id)
    owner_user_id = await users_repository.insert_user(
        session,
        org_id=org_id,
        email=owner_email,
        display_name=owner_display_name,
        password_hash=hash_password(owner_password),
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
    owner_email: str,
    owner_password: str,
    owner_display_name: str,
) -> CreatedOrg:
    """Create an org with preset roles and an owner in the caller's transaction.

    All inserts run inside a SAVEPOINT, so a duplicate slug or email leaves no partial
    rows even if the caller keeps using (and commits) the surrounding transaction.
    """
    name, slug, owner_email = name.strip(), slug.strip(), owner_email.strip()
    validate_org_input(name, slug, owner_email, owner_password)
    org_id = new_org_id()
    await set_org_context(session, org_id)
    try:
        async with session.begin_nested():
            owner_user_id = await insert_org_rows(
                session,
                org_id=org_id,
                name=name,
                slug=slug,
                owner_email=owner_email,
                owner_password=owner_password,
                owner_display_name=owner_display_name.strip() or owner_email.split("@")[0],
            )
    except IntegrityError as error:
        conflict = conflict_for(error)
        if conflict is None:
            raise
        raise conflict from error
    return CreatedOrg(org_id=org_id, owner_user_id=owner_user_id)
