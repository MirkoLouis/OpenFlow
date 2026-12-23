"""FastAPI application factory."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from openflow.api.routers import (
    applications,
    auth,
    candidates,
    demo,
    documents,
    health,
    jobs,
    jobs_queue,
    mfa,
    notifications,
    pipelines,
    roles,
    users,
)
from openflow.core.config import Settings, get_settings
from openflow.core.csrf import OriginCheckMiddleware
from openflow.core.db import engine_for, session_factory_for
from openflow.core.errors import install_error_handlers
from openflow.core.logging import RequestIdMiddleware, configure_logging
from openflow.core.mfa_secrets import SecretCipher
from openflow.core.no_store import NoStoreMiddleware
from openflow.core.rate_limit import LoginRateLimiter
from openflow.core.spa import mount_spa


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application: logging, engine, middleware, error handlers and routers."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        """Release database connections on shutdown."""
        yield
        await app.state.engine.dispose()

    # Built-in docs and schema are disabled: no public API docs, no unauthenticated schema.
    app = FastAPI(
        title="OpenFlow", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.settings = settings
    app.state.engine = engine_for(settings.database_url)
    app.state.session_factory = session_factory_for(app.state.engine)
    app.state.login_rate_limiter = LoginRateLimiter()
    app.state.secret_cipher = SecretCipher(settings.mfa_encryption_keys.get_secret_value())
    # Added first = inner, so origin rejections still pass through RequestIdMiddleware.
    app.add_middleware(OriginCheckMiddleware, allowed_origins=settings.allowed_origins)
    app.add_middleware(RequestIdMiddleware)
    # Outermost, so even origin rejections and validation errors carry the header.
    app.add_middleware(NoStoreMiddleware)
    install_error_handlers(app)
    app.include_router(health.router, prefix="/api")
    app.include_router(auth.router, prefix="/api")
    app.include_router(mfa.router, prefix="/api")
    app.include_router(roles.router, prefix="/api")
    app.include_router(users.router, prefix="/api")
    app.include_router(jobs.router, prefix="/api")
    app.include_router(jobs_queue.router, prefix="/api")
    app.include_router(candidates.router, prefix="/api")
    app.include_router(applications.router, prefix="/api")
    app.include_router(documents.router, prefix="/api")
    app.include_router(notifications.router, prefix="/api")
    app.include_router(pipelines.router, prefix="/api")
    # Off by default: the route hands out the sample password, so it does not exist otherwise.
    if settings.demo_tour:
        app.include_router(demo.router, prefix="/api")
    # Registered last so the catch-all never shadows an API route.
    if settings.web_dist_dir:
        mount_spa(app, Path(settings.web_dist_dir))
    return app
