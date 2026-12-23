"""Helpers of the lock tests: pause a request while it holds a lock and see who waits."""

import asyncio
from collections.abc import Awaitable, Callable
from types import ModuleType
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.mfa_helpers import rows

# Only a failsafe so that a broken test cannot hang; no assertion depends on it.
FAILSAFE_SECONDS = 10


def pause_after(
    monkeypatch: pytest.MonkeyPatch, module: ModuleType, name: str
) -> tuple[asyncio.Event, asyncio.Event]:
    """Make a repository function's first call wait after it returns; give (reached, resume)."""
    reached, resume = asyncio.Event(), asyncio.Event()
    real: Callable[..., Awaitable[Any]] = getattr(module, name)

    async def paused(*args: Any, **kwargs: Any) -> Any:
        """Run the real query, keeping its row lock while the test acts."""
        result = await real(*args, **kwargs)
        # A later call goes through, so a missing lock shows as a finished task, not a hang.
        if not reached.is_set():
            reached.set()
            await resume.wait()
        return result

    monkeypatch.setattr(module, name, paused)
    return reached, resume


async def done_or_blocked(owner_engine: AsyncEngine, org_id: UUID, task: asyncio.Task[Any]) -> str:
    """Wait until the task has finished or a database session waits for a lock."""
    async with asyncio.timeout(FAILSAFE_SECONDS):
        while not task.done():
            waiting = await rows(
                owner_engine,
                org_id,
                # pg_locks, because the owner role cannot see what the app role waits for.
                "SELECT 1 FROM pg_locks AS l JOIN pg_stat_activity AS a ON a.pid = l.pid "
                "WHERE a.datname = current_database() AND NOT l.granted",
            )
            if waiting:
                return "blocked"
            await asyncio.sleep(0.01)
    return "done"
