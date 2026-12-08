"""The worker main loop: drain, then sleep until a NOTIFY, the poll interval or shutdown."""

import asyncio
from pathlib import Path

import psycopg
import structlog

from openflow.core import error_catalog
from openflow.core.errors import AppError, log_app_error
from openflow.repositories.background_jobs import NOTIFY_CHANNEL
from openflow.worker.runner import Worker

logger = structlog.get_logger(__name__)

# Upper bound for establishing the listener connection.
CONNECT_TIMEOUT_SECONDS = 5


async def open_listener(listen_url: str) -> psycopg.AsyncConnection | None:
    """Connect and LISTEN on the jobs channel; None (after logging) when the database is down."""
    connection: psycopg.AsyncConnection | None = None
    try:
        # The timeout keeps an unreachable, silent host from blocking shutdown indefinitely.
        connection = await psycopg.AsyncConnection.connect(
            listen_url, autocommit=True, connect_timeout=CONNECT_TIMEOUT_SECONDS
        )
        # The channel is a fixed constant identifier, never input.
        await connection.execute(f"LISTEN {NOTIFY_CHANNEL}")
    except psycopg.Error as error:
        log_app_error(
            AppError(error_catalog.DEPENDENCY_DATABASE_UNAVAILABLE), cause=type(error).__name__
        )
        # Connected but LISTEN failed: do not leak the half-set-up connection.
        await close_quietly(connection)
        return None
    return connection


async def next_notification(connection: psycopg.AsyncConnection, timeout: float) -> bool:
    """Wait for one notification or the timeout; False (after logging) when the connection broke."""
    try:
        async for _ in connection.notifies(timeout=timeout, stop_after=1):
            break
    except psycopg.Error as error:
        log_app_error(
            AppError(error_catalog.DEPENDENCY_DATABASE_UNAVAILABLE), cause=type(error).__name__
        )
        return False
    return True


async def close_quietly(connection: psycopg.AsyncConnection | None) -> None:
    """Close the listener connection, ignoring errors from an already broken one."""
    if connection is None:
        return
    try:
        await connection.close()
    except psycopg.Error:
        # Nothing useful to do with a connection that cannot even close.
        logger.debug("listener_close_failed")


async def sleep_until_woken(
    connection: psycopg.AsyncConnection | None,
    poll_seconds: float,
    stop_task: asyncio.Task[bool],
) -> bool:
    """Sleep until NOTIFY, the poll interval or stop; False when the listener connection broke."""
    # Without a listener the poll interval is the only wake-up.
    if connection is None:
        await asyncio.wait({stop_task}, timeout=poll_seconds)
        return True
    notified = asyncio.create_task(next_notification(connection, poll_seconds))
    await asyncio.wait({notified, stop_task}, return_when=asyncio.FIRST_COMPLETED)
    # Stop arrived first: abandon the wait.
    if not notified.done():
        notified.cancel()
        await asyncio.gather(notified, return_exceptions=True)
        return True
    if notified.result():
        return True
    # The listener broke: back off for one poll interval (or stop) instead of spinning.
    await asyncio.wait({stop_task}, timeout=poll_seconds)
    return False


async def drain_or_stop(worker: Worker, stop_task: asyncio.Task[bool]) -> bool:
    """Drain the queue; True when stop arrived meanwhile (after the graceful shutdown)."""
    draining = asyncio.create_task(worker.drain())
    await asyncio.wait({draining, stop_task}, return_when=asyncio.FIRST_COMPLETED)
    # The drain finished by itself: surface its failure, if any.
    if draining.done() and not stop_task.done():
        draining.result()
        return False
    await worker.shutdown(draining)
    return True


async def run_forever(
    worker: Worker,
    listen_url: str,
    stop: asyncio.Event,
    health_file: Path | None,
    once: bool = False,
) -> None:
    """Drain, touch the health file, wait for a wake-up; repeat until stop (or once)."""
    stop_task = asyncio.create_task(stop.wait())
    connection = None if once else await open_listener(listen_url)
    try:
        # One iteration per wake-up.
        while True:
            if await drain_or_stop(worker, stop_task):
                return
            # Liveness signal for the container health check.
            if health_file is not None:
                health_file.touch()
            if once:
                return
            # A broken or missing listener is replaced on the next iteration; polling continues.
            if connection is None:
                connection = await open_listener(listen_url)
            if not await sleep_until_woken(connection, worker.config.poll_seconds, stop_task):
                await close_quietly(connection)
                connection = None
            if stop_task.done():
                return
    finally:
        stop_task.cancel()
        await close_quietly(connection)
