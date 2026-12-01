"""Liveness/readiness endpoint that also checks database connectivity."""

from typing import Annotated

import structlog
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core.db import get_session
from openflow.core.errors import AppError

router = APIRouter()
logger = structlog.get_logger(__name__)


@router.get("/health")
async def health(session: Annotated[AsyncSession, Depends(get_session)]) -> dict[str, str]:
    """Run SELECT 1; respond 503 database_unavailable when the database cannot answer."""
    try:
        await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError) as exc:
        logger.warning("health_database_unavailable", error=str(exc))
        raise AppError("database_unavailable", "Database unavailable", 503) from exc
    return {"status": "ok", "database": "ok"}
