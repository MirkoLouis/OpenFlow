"""Usernames: their format, uniqueness and where existing users get theirs from."""

import importlib.util
import uuid
from types import ModuleType

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.db import session_factory_for, set_org_context
from openflow.core.errors import AppError
from openflow.repositories import users as users_repository
from openflow.services import orgs as orgs_service
from openflow.services.orgs import create_org
from openflow.services.usernames import normalize_username
from tests.conftest import SERVER_DIR, SeededUser, seed_org

MIGRATION_PATH = SERVER_DIR / "alembic" / "versions" / "0009_usernames.py"


def load_migration() -> ModuleType:
    """Import the migration module by file path (its name is not a valid identifier)."""
    spec = importlib.util.spec_from_file_location("migration_0009", MIGRATION_PATH)
    # Fail closed: a missing migration file must not pass silently.
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("name", ["ada", "ben.reyes", "A_b-1", "ada@x.test", "a" * 64])
def test_accepted_usernames(name: str) -> None:
    """Letters, digits and . _ - @ are fine; the spelling is kept."""
    assert normalize_username(name) == name


def test_surrounding_spaces_are_dropped() -> None:
    """A pasted name often brings a space along."""
    assert normalize_username("  ada ") == "ada"


@pytest.mark.parametrize(
    "name",
    # The last one starts with a Cyrillic letter that looks like an "a".
    ["", "  ", "ab", "a" * 65, "a b", "ad\na", "a+b@x.test", "аda"],
)
def test_refused_usernames(name: str) -> None:
    """Anything else is refused, look-alike letters included."""
    with pytest.raises(AppError) as raised:
        normalize_username(name)
    assert raised.value.code == "user.invalid_username"


async def add_user(
    owner_engine: AsyncEngine, org_id: uuid.UUID, username: str, email: str | None
) -> uuid.UUID:
    """Commit a user without a role."""
    async with session_factory_for(owner_engine)() as session, session.begin():
        await set_org_context(session, org_id)
        return await users_repository.insert_user(
            session,
            org_id=org_id,
            username=username,
            display_name="X",
            password_hash="hash",
            email=email,
        )


async def test_backfill_uses_the_email(
    owner_engine: AsyncEngine, org_a: SeededUser, org_b: SeededUser
) -> None:
    """Users of every organization get their address as it is, unusual characters included."""
    first = await add_user(owner_engine, org_a.org_id, "placeholder-1", "a+b@x.test")
    second = await add_user(owner_engine, org_b.org_id, "placeholder-2", "Big@X.test")
    # The owners have no address here; only the two users above are part of this test.
    async with owner_engine.begin() as connection:
        for user in (org_a, org_b):
            await connection.execute(
                text("SELECT set_config('app.org_id', :org, true)"), {"org": str(user.org_id)}
            )
            await connection.execute(
                text("UPDATE users SET email = username WHERE id = :id"), {"id": user.user_id}
            )
        # No organization is selected, as in a real migration.
        await connection.execute(text("SELECT set_config('app.org_id', '', true)"))
        for statement in load_migration().BACKFILL_USERNAMES:
            await connection.execute(text(statement))
        forced = await connection.scalar(
            text("SELECT relforcerowsecurity FROM pg_class WHERE oid = 'users'::regclass")
        )
        assert forced is True
    names = {}
    for org_id, user_id in ((org_a.org_id, first), (org_b.org_id, second)):
        async with session_factory_for(owner_engine)() as session, session.begin():
            await set_org_context(session, org_id)
            names[user_id] = (await users_repository.get_profile(session, user_id)).username
    assert names == {first: "a+b@x.test", second: "Big@X.test"}


async def test_username_is_unique_whatever_the_case_or_organization(
    owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sign-in page does not ask for the organization, so a name can exist only once."""
    await seed_org(owner_engine, slug="org-a", username="ada")
    failed_id = uuid.uuid4()
    monkeypatch.setattr(orgs_service, "new_org_id", lambda: failed_id)
    async with session_factory_for(owner_engine)() as session, session.begin():
        with pytest.raises(AppError) as raised:
            await create_org(
                session,
                name="B",
                slug="org-b",
                owner_username="ADA",
                owner_password="correct horse",
                owner_display_name="Ada",
            )
        assert (raised.value.code, raised.value.status) == ("user.username_taken", 409)
        # The caller may go on and commit: nothing of the failed organization is left.
        await set_org_context(session, failed_id)
        assert await session.scalar(text("SELECT count(*) FROM orgs")) == 0


async def test_two_users_may_share_an_email_or_have_none(
    owner_engine: AsyncEngine, org_a: SeededUser, org_b: SeededUser
) -> None:
    """The address is only contact information."""
    await add_user(owner_engine, org_a.org_id, "ada", "office@x.test")
    await add_user(owner_engine, org_a.org_id, "ben", "office@x.test")
    await add_user(owner_engine, org_b.org_id, "cora", "office@x.test")
    await add_user(owner_engine, org_a.org_id, "dan", None)
    await add_user(owner_engine, org_a.org_id, "eve", None)
