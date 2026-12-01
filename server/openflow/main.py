"""FastAPI application factory."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from openflow.api.routers import health
from openflow.core.config import Settings, get_settings
from openflow.core.db import engine_for, session_factory_for
from openflow.core.errors import install_error_handlers
from openflow.core.logging import RequestIdMiddleware, configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application: logging, engine, middleware, error handlers and routers."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        """Release database connections on shutdown."""
        yield
        await app.state.engine.dispose()

    app = FastAPI(title="OpenFlow", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine_for(settings.database_url)
    app.state.session_factory = session_factory_for(app.state.engine)
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)
    app.include_router(health.router, prefix="/api")
    return app
