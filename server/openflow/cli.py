"""Command line interface: bootstrap tasks that run as the migration (owner) role."""

import asyncio
import os
from typing import Annotated

import typer

from openflow.core import error_catalog
from openflow.core.db import engine_for, session_factory_for
from openflow.core.errors import AppError
from openflow.services.demo import DemoSummary, seed_demo
from openflow.services.orgs import create_org

app = typer.Typer(help="OpenFlow administration commands.", no_args_is_help=True)


@app.callback()
def main() -> None:
    """Keep `create-org` a named subcommand even while it is the only one."""


def fail(message: str) -> typer.Exit:
    """Print the message to stderr and return an Exit(1) for the caller to raise."""
    typer.echo(message, err=True)
    return typer.Exit(code=1)


def first_line(error: Exception) -> str:
    """The first non-empty line of the error text, so the output stays a single line."""
    lines = [line.strip() for line in str(error).splitlines() if line.strip()]
    return lines[0] if lines else "unexpected failure"


def migration_database_url() -> str:
    """Read MIGRATION_DATABASE_URL directly (the CLI must not need app-only settings)."""
    url = os.environ.get("MIGRATION_DATABASE_URL")
    if not url:
        raise fail("Error: MIGRATION_DATABASE_URL is not set")
    return url


async def create_org_in_database(
    url: str, name: str, slug: str, owner_email: str, owner_name: str, password: str
) -> str:
    """Create the org in one transaction and return its id."""
    engine = engine_for(url)
    try:
        async with session_factory_for(engine)() as session, session.begin():
            created = await create_org(
                session,
                name=name,
                slug=slug,
                owner_email=owner_email,
                owner_password=password,
                owner_display_name=owner_name,
            )
            return str(created.org_id)
    finally:
        await engine.dispose()


async def seed_demo_in_database(url: str, password: str | None = None) -> DemoSummary:
    """Seed both demo orgs in one transaction (all or nothing) and return the summary."""
    engine = engine_for(url)
    try:
        async with session_factory_for(engine)() as session, session.begin():
            return await seed_demo(session, password)
    finally:
        await engine.dispose()


@app.command("create-org")
def create_org_command(
    name: Annotated[str, typer.Option(help="Organization display name.")],
    slug: Annotated[str, typer.Option(help="URL-safe unique slug, e.g. acme-hr.")],
    owner_email: Annotated[str, typer.Option(help="Email of the first owner user.")],
    owner_name: Annotated[
        str | None, typer.Option(help="Owner display name (default: email local part).")
    ] = None,
) -> None:
    """Create an organization with its preset roles and an owner user."""
    url = migration_database_url()
    password = typer.prompt("Owner password", hide_input=True, confirmation_prompt=True)
    display_name = owner_name or owner_email.partition("@")[0]
    try:
        org_id = asyncio.run(
            create_org_in_database(url, name, slug, owner_email, display_name, password)
        )
    except AppError as error:
        raise fail(f"Error: {error.message}") from error
    except Exception as error:
        # Anything else (e.g. database unreachable): one line, no traceback.
        raise fail(f"Error: {type(error).__name__}: {first_line(error)}") from error
    typer.echo(org_id)


@app.command("seed-demo")
def seed_demo_command(
    if_missing: Annotated[
        bool, typer.Option("--if-missing", help="Exit 0 when the demo data already exists.")
    ] = False,
    password: Annotated[
        str | None,
        typer.Option(
            "--password",
            envvar="DEMO_PASSWORD",
            help="Password for every demo user (default: random).",
        ),
    ] = None,
) -> None:
    """Create the demo-a and demo-b orgs with one user per role and sample candidates."""
    url = migration_database_url()
    try:
        summary = asyncio.run(seed_demo_in_database(url, password))
    except AppError as error:
        # With --if-missing an existing demo is the expected steady state, not a failure.
        if if_missing and error.code == error_catalog.DEMO_EXISTS.code:
            typer.echo("Demo data already present")
            return
        raise fail(f"Error: {error.message}") from error
    except Exception as error:
        # Anything else (e.g. database unreachable): one line, no traceback.
        raise fail(f"Error: {type(error).__name__}: {first_line(error)}") from error
    # A chosen password is known to the caller, so the "shown once" header is for random ones.
    if password is None:
        typer.echo("Demo users (the password is shown once):")
    else:
        typer.echo("Demo users:")
    for email in summary.emails:
        typer.echo(f"  {email}")
    typer.echo(f"Password: {summary.password}")
