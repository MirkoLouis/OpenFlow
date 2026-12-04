"""Liveness/readiness endpoint that also checks database connectivity."""

from fastapi import APIRouter, Depends
from sqlalchemy import text

from openflow.core.authz import public_route
from openflow.core.db import DbSession

router = APIRouter()


@router.get("/health", dependencies=[Depends(public_route())])
async def health(session: DbSession) -> dict[str, str]:
    """Run SELECT 1; connectivity failures surface as 503 dependency.database_unavailable."""
    # No local handling: the shared database handler maps connectivity failures (and logs the
    # cause) and treats every other database failure as an internal error.
    await session.execute(text("SELECT 1"))
    return {"status": "ok", "database": "ok"}
