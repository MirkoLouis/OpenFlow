"""Command line interface: bootstrap tasks that run as the migration (owner) role."""

import asyncio
import os
import signal
import socket
import sys
from collections.abc import Coroutine
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any, get_args

import typer
from sqlalchemy import make_url

from openflow.core import error_catalog
from openflow.core.config import LogLevel
from openflow.core.db import engine_for, session_factory_for
from openflow.core.error_catalog import ErrorKind
from openflow.core.errors import (
    AppError,
    as_app_error,
    cause_for_log,
    log_app_error,
    refine_origin,
)
from openflow.core.logging import configure_logging
from openflow.core.mfa_secrets import new_encryption_key
from openflow.documents.config import DocumentSettings, load_document_settings
from openflow.documents.convert import Converter
from openflow.email.backends import backend_from_settings
from openflow.email.config import EmailSettings
from openflow.services.demo import DemoSummary, seed_demo
from openflow.services.mfa import reset as reset_mfa
from openflow.services.orgs import create_org
from openflow.worker.handlers import build_handlers
from openflow.worker.loop import run_forever
from openflow.worker.runner import Worker, WorkerConfig

app = typer.Typer(help="OpenFlow administration commands.", no_args_is_help=True)


# Upper bound of --concurrency (each concurrent job holds one database connection).
MAX_CONCURRENCY = 32


def log_level_from_environment() -> str:
    """LOG_LEVEL (any casing, default INFO), validated against the API settings' level names."""
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    # Fail fast on a typo instead of silently logging at the wrong level.
    if level not in get_args(LogLevel):
        names = ", ".join(get_args(LogLevel))
        raise fail_with(
            AppError(error_catalog.CONFIG_MISSING_SETTING, f"LOG_LEVEL must be one of: {names}")
        )
    return level


@app.callback()
def main() -> None:
    """Keep `create-org` a named subcommand even while it is the only one; log JSON to stderr."""
    # stdout carries command results (e.g. the org id), so log lines go to stderr.
    configure_logging(log_level_from_environment(), sys.stderr)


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


def run_command[T](coroutine: Coroutine[Any, Any, T]) -> T:
    """Run the coroutine to completion, raising any failure as an AppError (no tracebacks)."""
    try:
        return asyncio.run(coroutine)
    except Exception as error:
        raise as_app_error(error) from error


def migration_database_url() -> str:
    """Read MIGRATION_DATABASE_URL directly (the CLI must not need app-only settings)."""
    url = os.environ.get("MIGRATION_DATABASE_URL")
    if not url:
        raise fail_with(
            AppError(error_catalog.CONFIG_MISSING_SETTING, "MIGRATION_DATABASE_URL is not set")
        )
    return url


async def create_org_in_database(
    url: str,
    name: str,
    slug: str,
    owner_username: str,
    owner_email: str | None,
    owner_name: str,
    password: str,
) -> str:
    """Create the org in one transaction and return its id."""
    engine = engine_for(url)
    try:
        async with session_factory_for(engine)() as session, session.begin():
            created = await create_org(
                session,
                name=name,
                slug=slug,
                owner_username=owner_username,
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
    owner_username: Annotated[str, typer.Option(help="What the first owner signs in with.")],
    owner_email: Annotated[
        str | None, typer.Option(help="Contact address of the owner (optional).")
    ] = None,
    owner_name: Annotated[
        str | None, typer.Option(help="Owner display name (default: username before any @).")
    ] = None,
) -> None:
    """Create an organization with its preset roles and an owner user."""
    url = migration_database_url()
    password = typer.prompt("Owner password", hide_input=True, confirmation_prompt=True)
    display_name = owner_name or owner_username.partition("@")[0]
    try:
        org_id = run_command(
            create_org_in_database(
                url, name, slug, owner_username, owner_email, display_name, password
            )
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
    for username in summary.usernames:
        typer.echo(f"  {username}")
    typer.echo(f"Password: {summary.password}")


@app.command("new-mfa-key")
def new_mfa_key_command() -> None:
    """Print a new key for MFA_ENCRYPTION_KEYS (needs no database or other setting)."""
    typer.echo(new_encryption_key())


async def reset_mfa_in_database(url: str, username: str) -> None:
    """Reset the user's MFA in one transaction (the deletes and the audit row go together)."""
    engine = engine_for(url)
    try:
        async with session_factory_for(engine)() as session, session.begin():
            await reset_mfa(session, username)
    finally:
        await engine.dispose()


@app.command("reset-mfa")
def reset_mfa_command(
    username: Annotated[str, typer.Option(help="Who lost the authenticator.")],
) -> None:
    """Remove a user's authenticator, recovery codes and sessions (needs no encryption key)."""
    url = migration_database_url()
    try:
        run_command(reset_mfa_in_database(url, username))
    except AppError as error:
        raise fail_with(error) from error
    typer.echo(
        "MFA reset and all sessions ended. If they need MFA, they set it up at the next sign-in."
    )


def database_url() -> str:
    """Read DATABASE_URL directly (the worker must not need the API's settings)."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise fail_with(AppError(error_catalog.CONFIG_MISSING_SETTING, "DATABASE_URL is not set"))
    return url


def worker_pool_size(concurrency: int) -> int:
    """Connections the worker's pool keeps: one per concurrent job plus claim and renewal."""
    return concurrency + 2


async def run_worker(
    url: str,
    config: WorkerConfig,
    email_settings: EmailSettings,
    document_settings: DocumentSettings,
    health_file: Path | None,
    once: bool,
) -> None:
    """Run the worker loop until SIGTERM/SIGINT (or until the queue is drained with --once)."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    # Both signals request a graceful shutdown.
    for signal_number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signal_number, stop.set)
    # Up to `concurrency` job sessions plus the claim and the lease renewal hold connections.
    engine = engine_for(url, pool_size=worker_pool_size(config.concurrency))
    # The LISTEN connection speaks plain psycopg: swap the SQLAlchemy driver name.
    listen_url = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    try:
        session_factory = session_factory_for(engine)
        handlers = build_handlers(
            backend_from_settings(email_settings, session_factory),
            Converter(document_settings),
            document_settings.file_storage_dir,
        )
        worker = Worker(session_factory, config, handlers=handlers)
        await run_forever(worker, listen_url, stop, health_file, once=once)
    finally:
        await engine.dispose()


@app.command("worker")
def worker_command(
    concurrency: Annotated[
        int, typer.Option(min=1, max=MAX_CONCURRENCY, help="Jobs processed in parallel.")
    ] = 4,
    once: Annotated[bool, typer.Option("--once", help="Drain the queue, then exit.")] = False,
    lease_seconds: Annotated[float, typer.Option(min=0.1, help="Job lease length.")] = 120,
    poll_seconds: Annotated[
        float, typer.Option(min=0.05, help="Fallback poll interval without NOTIFY.")
    ] = 5,
    shutdown_grace_seconds: Annotated[
        float, typer.Option(min=0, help="Wait for in-flight jobs on SIGTERM before releasing.")
    ] = 30,
    health_file: Annotated[
        Path | None, typer.Option(help="File refreshed every 5 s while the worker runs (liveness).")
    ] = None,
) -> None:
    """Run the background job worker (LISTEN/NOTIFY with a polling fallback)."""
    url = database_url()
    # Fail fast, before any connection, when the email settings are absent or invalid.
    try:
        email_settings = EmailSettings.from_env()
    except AppError as error:
        raise fail_with(error) from error
    # Same for the document storage directory and LibreOffice settings.
    try:
        document_settings = load_document_settings()
    except AppError as error:
        raise fail_with(error) from error
    config = WorkerConfig(
        worker_id=f"{socket.gethostname()}:{os.getpid()}",
        concurrency=concurrency,
        lease=timedelta(seconds=lease_seconds),
        poll_seconds=poll_seconds,
        shutdown_grace_seconds=shutdown_grace_seconds,
    )
    try:
        run_command(run_worker(url, config, email_settings, document_settings, health_file, once))
    except AppError as error:
        raise fail_with(error) from error
