"""Org creation: preset roles, owner user, audit row, atomicity, validation and the CLI."""

import uuid
from uuid import UUID

import pytest
import typer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from typer.testing import CliRunner

from openflow.cli import app, log_level_from_environment, worker_pool_size
from openflow.core.db import engine_for, set_org_context
from openflow.core.errors import AppError
from openflow.core.mfa_secrets import SecretCipher
from openflow.core.permissions import REGISTRY
from openflow.core.security import hash_password, verify_password
from openflow.repositories import pipelines as pipelines_repository
from openflow.services import orgs as orgs_service
from openflow.services.orgs import CreatedOrg, create_org
from openflow.services.roles import PRESET_ROLES

PRESET_KEYS = {"owner", "hr_admin", "recruiter", "hiring_manager", "evaluator", "viewer"}
COUNTED_TABLES = (
    "orgs",
    "users",
    "roles",
    "role_grants",
    "user_roles",
    "audit_log",
    "pipeline_templates",
    "pipeline_versions",
    "form_definitions",
)


async def make_org(
    session: AsyncSession,
    slug: str = "org-a",
    username: str = "a@x.test",
    name: str = "Org A",
) -> CreatedOrg:
    """Create an org through the service with fixed valid defaults."""
    return await create_org(
        session,
        name=name,
        slug=slug,
        owner_username=username,
        owner_password="correct horse",
        owner_display_name="A",
    )


async def role_keys(session: AsyncSession, org_id: UUID) -> set[str]:
    """Role keys of the org (sets the tenant context first)."""
    await set_org_context(session, org_id)
    result = await session.execute(text("SELECT key FROM roles"))
    return {row.key for row in result}


async def grants_of(session: AsyncSession, org_id: UUID, role_key: str) -> dict[str, str]:
    """permission_key -> scope for one role of the org."""
    await set_org_context(session, org_id)
    result = await session.execute(
        text(
            "SELECT g.permission_key, g.scope FROM role_grants g "
            "JOIN roles r ON r.id = g.role_id WHERE r.key = :key"
        ),
        {"key": role_key},
    )
    return {row.permission_key: row.scope for row in result}


async def count_rows(session: AsyncSession, org_id: UUID, table: str) -> int:
    """Row count of a fixed allowlisted table within the org context."""
    assert table in COUNTED_TABLES
    await set_org_context(session, org_id)
    result = await session.execute(text(f"SELECT count(*) FROM {table}"))
    return result.scalar_one()


async def test_create_org_seeds_six_presets(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    assert await role_keys(owner_session, created.org_id) == PRESET_KEYS


async def test_owner_role_locked_and_has_every_permission(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    grants = await grants_of(owner_session, created.org_id, "owner")
    assert grants == {key: "all" for key in REGISTRY}
    result = await owner_session.execute(text("SELECT key, is_locked, preset_key FROM roles"))
    locked = {row.key: (row.is_locked, row.preset_key) for row in result}
    assert locked["owner"] == (True, "owner")
    assert all(not is_locked for key, (is_locked, _) in locked.items() if key != "owner")


async def test_owner_user_has_owner_role_and_argon2_hash(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session, username="Owner@X.test")
    result = await owner_session.execute(
        text(
            "SELECT u.username, u.email, u.password_hash, u.is_active, r.key FROM users u "
            "JOIN user_roles ur ON ur.user_id = u.id JOIN roles r ON r.id = ur.role_id "
            "WHERE u.id = :id"
        ),
        {"id": created.owner_user_id},
    )
    row = result.one()
    assert row.key == "owner" and row.is_active
    assert row.username == "Owner@X.test"  # citext keeps the case, compares insensitively
    assert row.email is None
    assert row.password_hash.startswith("$argon2id$")
    assert verify_password(row.password_hash, "correct horse")


async def test_stored_permission_keys_are_all_registered(owner_session: AsyncSession) -> None:
    """Every permission key persisted in role_grants exists in the registry."""
    created = await make_org(owner_session)
    await set_org_context(owner_session, created.org_id)
    result = await owner_session.execute(text("SELECT DISTINCT permission_key FROM role_grants"))
    stored = {row.permission_key for row in result}
    assert stored
    assert stored <= REGISTRY.keys()


async def test_evaluator_grants_match_spec(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    grants = await grants_of(owner_session, created.org_id, "evaluator")
    assert grants == {
        "job.view": "assigned",
        "candidate.view": "assigned",
        "application.view": "assigned",
        "evaluation.submit": "assigned",
        "evaluation.view_own": "own",
    }


async def test_hr_admin_excludes_only_org_settings_and_backup(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    grants = await grants_of(owner_session, created.org_id, "hr_admin")
    assert set(grants) == set(REGISTRY) - {"org.settings", "backup.run"}
    assert set(grants.values()) == {"all"}


async def test_recruiter_grants(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    grants = await grants_of(owner_session, created.org_id, "recruiter")
    assert "candidate.view_sensitive" in grants
    assert "application.override_gate" not in grants
    assert {"evaluation.view_own", "evaluation.view_others"} <= set(grants)
    assert "evaluation.submit" not in grants
    assert "role.manage" not in grants and "user.invite" not in grants
    assert set(grants.values()) == {"all"}


async def test_hiring_manager_grants(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    grants = await grants_of(owner_session, created.org_id, "hiring_manager")
    assert set(grants) == {
        "job.view",
        "candidate.view",
        "application.view",
        "application.move",
        "application.reject",
        "evaluation.submit",
        "evaluation.view_own",
        "evaluation.view_others",
        "document.view",
        "report.view",
    }
    assert set(grants.values()) == {"assigned"}


async def test_viewer_has_every_view_key(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    grants = await grants_of(owner_session, created.org_id, "viewer")
    # The Operations area (jobs.view) and the user list are reserved for owner and hr_admin.
    expected = {
        key
        for key in REGISTRY
        if key.partition(".")[2].startswith("view")
        and REGISTRY[key].area != "Operations"
        and key != "user.view"
    }
    assert set(grants) == expected
    assert {"audit_log.view", "report.view", "pipeline.view"} <= expected
    assert set(grants.values()) == {"all"}


def test_preset_definitions_are_closed_under_dependencies() -> None:
    assert set(PRESET_ROLES) == PRESET_KEYS
    # Every granted key's dependencies are granted too, in every preset.
    for preset in PRESET_ROLES.values():
        for key in preset.grants:
            assert set(REGISTRY[key].depends_on) <= set(preset.grants), key
    assert PRESET_ROLES["owner"].locked
    assert not any(preset.locked for key, preset in PRESET_ROLES.items() if key != "owner")


async def test_preset_grants_include_dependencies_in_database(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    for role_key in PRESET_KEYS:
        grants = await grants_of(owner_session, created.org_id, role_key)
        for key in grants:
            assert set(REGISTRY[key].depends_on) <= set(grants), (role_key, key)


async def test_create_org_writes_audit_row(owner_session: AsyncSession) -> None:
    created = await make_org(owner_session)
    # Seed installs write their own audit rows; this test covers the org.create one.
    result = await owner_session.execute(
        text("SELECT * FROM audit_log WHERE action = 'org.create'")
    )
    row = result.one()
    assert row.action == "org.create"
    assert row.entity_type == "org"
    assert row.entity_id == created.org_id
    assert row.org_id == created.org_id
    assert row.actor_id == created.owner_user_id
    assert row.data == {"slug": "org-a", "name": "Org A"}
    assert "correct horse" not in str(row.data)


async def test_create_org_duplicate_is_atomic(
    owner_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await make_org(owner_session)
    before = {
        table: await count_rows(owner_session, first.org_id, table) for table in COUNTED_TABLES
    }
    # Pin the second org id so its (RLS-hidden) rows can be counted afterwards.
    second_id = uuid.uuid4()
    monkeypatch.setattr(orgs_service, "new_org_id", lambda: second_id)
    with pytest.raises(AppError) as raised:
        await make_org(owner_session, slug="org-a", username="b@x.test")
    assert raised.value.code == "org.slug_taken"
    # Nothing of the failed attempt remains, and the first org is untouched.
    for table in COUNTED_TABLES:
        assert await count_rows(owner_session, second_id, table) == 0, table
        assert await count_rows(owner_session, first.org_id, table) == before[table], table


async def test_create_org_rolls_back_when_seed_install_fails(
    owner_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure inside the seed install leaves no org, role, user or pipeline rows behind."""
    failed_id = uuid.uuid4()
    monkeypatch.setattr(orgs_service, "new_org_id", lambda: failed_id)
    calls = 0
    original = pipelines_repository.insert_form_definition

    async def fail_on_second_form(*args: object, **kwargs: object) -> UUID:
        """Let the first form insert succeed, then blow up mid-install."""
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("boom")
        return await original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(pipelines_repository, "insert_form_definition", fail_on_second_form)
    with pytest.raises(RuntimeError, match="boom"):
        await make_org(owner_session)
    # The failing path really ran past the first insert before aborting.
    assert calls == 2
    for table in COUNTED_TABLES:
        assert await count_rows(owner_session, failed_id, table) == 0, table


async def test_create_org_duplicate_username_other_slug(
    owner_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await make_org(owner_session)
    second_id = uuid.uuid4()
    monkeypatch.setattr(orgs_service, "new_org_id", lambda: second_id)
    with pytest.raises(AppError) as raised:
        await make_org(owner_session, slug="org-b", username="A@X.test")
    assert raised.value.code == "user.username_taken"
    assert raised.value.status == 409
    assert await count_rows(owner_session, first.org_id, "users") == 1
    assert await count_rows(owner_session, second_id, "orgs") == 0
    monkeypatch.undo()
    # The session stays usable after the savepoint rollback.
    third = await make_org(owner_session, slug="org-c", username="c@x.test")
    assert await role_keys(owner_session, third.org_id) == PRESET_KEYS


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"slug": "Bad Slug"}, "slug"),
        ({"slug": "-bad"}, "slug"),
        ({"slug": "a" * 64}, "slug"),
        ({"slug": ""}, "slug"),
        ({"name": "   "}, "name"),
        ({"username": "a b"}, "username"),
        ({"email": "no-at-sign"}, "email"),
        ({"password": "short"}, "password"),
    ],
)
async def test_create_org_validates_input(
    owner_session: AsyncSession, overrides: dict[str, str], fragment: str
) -> None:
    arguments = {
        "name": "Org A",
        "slug": "org-a",
        "username": "ada",
        "email": "a@x.test",
        "password": "correct horse",
    } | overrides
    with pytest.raises(AppError) as raised:
        await create_org(
            owner_session,
            name=arguments["name"],
            slug=arguments["slug"],
            owner_username=arguments["username"],
            owner_email=arguments["email"],
            owner_password=arguments["password"],
            owner_display_name="A",
        )
    expected = {
        "slug": "org.invalid_slug",
        "name": "org.invalid_name",
        "username": "user.invalid_username",
        "email": "user.invalid_email",
        "password": "org.password_too_short",
    }
    assert raised.value.code == expected[fragment]
    assert fragment in raised.value.message.lower()


def test_password_hash_roundtrip_and_bad_hash() -> None:
    hashed = hash_password("secret-pass")
    assert hashed.startswith("$argon2id$")
    assert verify_password(hashed, "secret-pass")
    assert not verify_password(hashed, "other")
    assert not verify_password("not-a-hash", "secret-pass")


def test_cli_create_org(cli_database_env: None) -> None:
    result = CliRunner().invoke(
        app,
        ["create-org", "--name", "CLI Org", "--slug", "cli-org", "--owner-username", "cli@x.test"],
        input="pw-long-enough\npw-long-enough\n",
    )
    assert result.exit_code == 0, result.output
    # The last output line is the new org id.
    assert UUID(result.stdout.strip().splitlines()[-1]).version == 7


def test_cli_create_org_with_an_email(cli_database_env: None) -> None:
    """The contact address is optional, but a wrong one is refused."""
    arguments = ["create-org", "--name", "X", "--slug", "x", "--owner-username", "ada"]
    password = "pw-long-enough\npw-long-enough\n"
    refused = CliRunner().invoke(app, [*arguments, "--owner-email", "nope"], input=password)
    assert refused.exit_code != 0
    assert "user.invalid_email" in refused.stderr
    accepted = CliRunner().invoke(app, [*arguments, "--owner-email", "a@x.test"], input=password)
    assert accepted.exit_code == 0, accepted.output


def test_cli_create_org_duplicate_exits_conflict(cli_database_env: None) -> None:
    arguments = ["create-org", "--name", "X", "--slug", "dup", "--owner-username", "dup@x.test"]
    runner = CliRunner()
    first = runner.invoke(app, arguments, input="pw-long-enough\npw-long-enough\n")
    assert first.exit_code == 0, first.output
    second = runner.invoke(
        app,
        [*arguments[:-1], "other@x.test"],
        input="pw-long-enough\npw-long-enough\n",
    )
    assert second.exit_code == 5
    assert "slug" in second.stderr.lower()
    assert "Traceback" not in second.output


def test_cli_requires_migration_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    result = CliRunner().invoke(
        app,
        ["create-org", "--name", "X", "--slug", "x", "--owner-username", "x@x.test"],
        input="pw-long-enough\npw-long-enough\n",
    )
    assert result.exit_code == 1
    assert "MIGRATION_DATABASE_URL" in result.stderr


def test_cli_unreachable_database_exits_dependency_without_traceback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A database that is down is one stderr line and exit 6 (dependency)."""
    monkeypatch.setenv(
        "MIGRATION_DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:1/openflow_test"
    )
    result = CliRunner().invoke(
        app,
        ["create-org", "--name", "X", "--slug", "x", "--owner-username", "x@x.test"],
        input="pw-long-enough\npw-long-enough\n",
    )
    assert result.exit_code == 6
    assert result.stderr.startswith("Error [dependency.database_unavailable]:")
    # One human line; the JSON log line (with the traceback) follows it on stderr.
    error_lines = [line for line in result.stderr.splitlines() if line.startswith("Error [")]
    assert len(error_lines) == 1
    assert "Traceback" not in error_lines[0] and "Traceback" not in result.stdout


def test_worker_rejects_out_of_range_concurrency(monkeypatch: pytest.MonkeyPatch) -> None:
    """--concurrency outside 1..32 is a usage error (exit 2) before anything connects."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:1/x")
    for value in ("0", "33"):
        result = CliRunner().invoke(app, ["worker", "--once", "--concurrency", value])
        assert result.exit_code == 2, value


def test_worker_pool_covers_concurrency_plus_claim_and_renewal() -> None:
    """The engine keeps one connection per concurrent job plus two for claim and renewal."""
    assert worker_pool_size(4) == 6
    engine = engine_for("postgresql+psycopg://u:p@127.0.0.1:1/x", pool_size=worker_pool_size(32))
    assert engine.pool.size() == 34  # pyright: ignore[reportAttributeAccessIssue]


def test_log_level_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """LOG_LEVEL is honoured in any casing, defaults to INFO and rejects unknown names."""
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    assert log_level_from_environment() == "INFO"
    monkeypatch.setenv("LOG_LEVEL", "debug")
    assert log_level_from_environment() == "DEBUG"
    monkeypatch.setenv("LOG_LEVEL", "LOUD")
    with pytest.raises(typer.Exit):
        log_level_from_environment()


def test_cli_configures_logging_with_log_level(monkeypatch: pytest.MonkeyPatch) -> None:
    """The CLI callback passes LOG_LEVEL to configure_logging."""
    seen: list[str] = []
    monkeypatch.setattr(
        "openflow.cli.configure_logging", lambda level, stream=None: seen.append(level)
    )
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    CliRunner().invoke(app, ["seed-demo"])
    assert seen == ["WARNING"]


def test_new_mfa_key_prints_a_usable_key_without_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """new-mfa-key needs no database or other setting and prints one working key."""
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    result = CliRunner().invoke(app, ["new-mfa-key"])
    assert result.exit_code == 0
    cipher = SecretCipher(result.stdout.strip())
    user_id = uuid.uuid4()
    assert cipher.decrypt(user_id, cipher.encrypt(user_id, "ABC")) == "ABC"
