"""Command line interface: bootstrap tasks that run as the migration (owner) role."""

import asyncio
import os
import sys
from collections.abc import Coroutine
from typing import Annotated, Any

import typer
from sqlalchemy.exc import InterfaceError, OperationalError

from openflow.core import error_catalog
from openflow.core.db import engine_for, session_factory_for
from openflow.core.error_catalog import ErrorKind
from openflow.core.errors import (
    AppError,
    cause_for_log,
    database_error_spec,
    log_app_error,
    origin_of_exception,
    refine_origin,
)
from openflow.core.logging import configure_logging
from openflow.services.demo import DemoSummary, seed_demo
from openflow.services.orgs import create_org

app = typer.Typer(help="OpenFlow administration commands.", no_args_is_help=True)


@app.callback()
def main() -> None:
    """Keep `create-org` a named subcommand even while it is the only one; log JSON to stderr."""
    # stdout carries command results (e.g. the org id), so log lines go to stderr.
    configure_logging("INFO", sys.stderr)


# CLI exit code per error kind (internal is the generic failure, 1).
EXIT_CODES: dict[ErrorKind, int] = {
    "internal": 1,
    "validation": 2,
    "not_found": 3,
    "permission": 4,
    "conflict": 5,
    "dependency": 6,
    "rate_limited": 7,
}


def exit_code_for(kind: ErrorKind) -> int:
    """The process exit code for an error kind."""
    return EXIT_CODES[kind]


def fail_with(err: AppError) -> typer.Exit:
    """Print `Error [code]: message` to stderr, log the error and return the Exit to raise."""
    # Keep the output one line even when a message spans several.
    message = " ".join(err.message.split())
    typer.echo(f"Error [{err.code}]: {message}", err=True)
    # The log line carries the origin and, for server side failures, the cause's traceback.
    refine_origin(err)
    # No request exists here: ids are explicitly null, never read from a leftover log context.
    context = {"exc_info": cause} if (cause := cause_for_log(err)) else {}
    log_app_error(err, request_id=None, org_id=None, **context)
    return typer.Exit(code=exit_code_for(err.kind))


def to_app_error(error: Exception) -> AppError:
    """Normalize any failure to a taxonomy error (database trouble keeps its dependency code)."""
    if isinstance(error, AppError):
        return error
    origin = origin_of_exception(error)
    # Connectivity, deadlock and timeout failures map exactly like the API handlers (which are
    # registered for these two types only); other database errors stay internal.
    spec = (
        database_error_spec(error) if isinstance(error, OperationalError | InterfaceError) else None
    )
    if spec is not None:
        return AppError(spec, cause_origin=origin)
    # Name the exception type only: its text may carry connection strings or SQL.
    message = f"{error_catalog.INTERNAL_UNEXPECTED.message} ({type(error).__name__})"
    return AppError(error_catalog.INTERNAL_UNEXPECTED, message, cause_origin=origin)


def run_command[T](coroutine: Coroutine[Any, Any, T]) -> T:
    """Run the coroutine to completion, raising any failure as an AppError (no tracebacks)."""
    try:
        return asyncio.run(coroutine)
    except Exception as error:
        raise to_app_error(error) from error


def migration_database_url() -> str:
    """Read MIGRATION_DATABASE_URL directly (the CLI must not need app-only settings)."""
    url = os.environ.get("MIGRATION_DATABASE_URL")
    if not url:
        raise fail_with(
            AppError(error_catalog.CONFIG_MISSING_SETTING, "MIGRATION_DATABASE_URL is not set")
        )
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
        org_id = run_command(
            create_org_in_database(url, name, slug, owner_email, display_name, password)
        )
    except AppError as error:
        raise fail_with(error) from error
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
        summary = run_command(seed_demo_in_database(url, password))
    except AppError as error:
        # With --if-missing an existing demo is the expected steady state, not a failure.
        if if_missing and error.code == error_catalog.DEMO_EXISTS.code:
            typer.echo("Demo data already present")
            return
        raise fail_with(error) from error
    # A chosen password is known to the caller, so the "shown once" header is for random ones.
    if password is None:
        typer.echo("Demo users (the password is shown once):")
    else:
        typer.echo("Demo users:")
    for email in summary.emails:
        typer.echo(f"  {email}")
    typer.echo(f"Password: {summary.password}")
