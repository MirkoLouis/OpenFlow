"""Liveness/readiness endpoint that also checks database connectivity."""

import structlog
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from openflow.core.authz import public_route
from openflow.core.db import DbSession
from openflow.core.errors import AppError

router = APIRouter()
logger = structlog.get_logger(__name__)


@router.get("/health", dependencies=[Depends(public_route())])
async def health(session: DbSession) -> dict[str, str]:
    """Run SELECT 1; respond 503 database_unavailable when the database cannot answer."""
    try:
        await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError) as exc:
        logger.warning("health_database_unavailable", error=str(exc))
        raise AppError("database_unavailable", "Database unavailable", 503) from exc
    return {"status": "ok", "database": "ok"}
