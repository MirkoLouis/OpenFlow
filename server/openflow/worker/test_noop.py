"""Test-only job handler: sleeps, fails on request, or posts to a sink configured by env."""

import asyncio
import json
import os
import urllib.request
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import error_catalog
from openflow.core.error_catalog import CATALOG
from openflow.core.errors import AppError

if TYPE_CHECKING:
    from openflow.worker.handlers import JobContext

# The sink URL comes from the environment only, never from a job payload.
SINK_URL_ENV = "OPENFLOW_TEST_NOOP_SINK_URL"
SINK_TIMEOUT_SECONDS = 5


def post_to_sink(url: str, ctx: JobContext) -> None:
    """POST the job id with its idempotency key; any network error or non-2xx is a sink failure."""
    request = urllib.request.Request(  # noqa: S310 - the URL is operator configuration
        url,
        data=json.dumps({"job_id": str(ctx.job_id)}).encode(),
        headers={"Content-Type": "application/json", "Idempotency-Key": ctx.idempotency_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=SINK_TIMEOUT_SECONDS) as response:  # noqa: S310
            acknowledged = 200 <= response.status < 300
    except OSError as error:
        # URLError and HTTPError (non-2xx) are OSErrors; normalise them to the taxonomy.
        raise AppError(error_catalog.DEPENDENCY_TEST_SINK_FAILED) from error
    # Defensive: urlopen raises for most non-2xx, but redirects or 1xx could slip through.
    if not acknowledged:
        raise AppError(error_catalog.DEPENDENCY_TEST_SINK_FAILED)


async def run(session: AsyncSession, ctx: JobContext) -> None:
    """Do what the payload asks: sleep, fail with a catalog code, raise, then post to the sink."""
    payload = ctx.payload
    # Simulate slow work (used by the lease and concurrency tests).
    if "sleep_ms" in payload:
        await asyncio.sleep(int(payload["sleep_ms"]) / 1000)
    # Fail with the requested registered error.
    if "fail_code" in payload:
        spec = CATALOG[str(payload["fail_code"])]
        raise AppError(spec)
    # Simulate a defect: an exception outside the taxonomy.
    if payload.get("raise_unexpected"):
        raise RuntimeError("test_noop was asked to raise an unexpected error")
    sink_url = os.environ.get(SINK_URL_ENV)
    # No sink configured: nothing else to do.
    if not sink_url:
        return
    await asyncio.to_thread(post_to_sink, sink_url, ctx)
