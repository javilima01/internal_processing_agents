"""FastAPI application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.adapters.inbound.http.error_handlers import register_exception_handlers
from app.adapters.inbound.http.router import router
from app.bootstrap import build_container
from app.config import Settings

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application.

    Accepting settings makes the app easy to create with a temporary agents
    folder in tests without touching environment variables.
    """
    resolved_settings = settings or Settings.from_env()
    container = build_container(resolved_settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "Starting %s; agents directory: %s",
            resolved_settings.app_name,
            resolved_settings.agents_dir,
        )
        try:
            yield
        finally:
            await container.executor.shutdown()

    app = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        description=(
            "Control plane for starting, inspecting, redirecting and stopping "
            "the agents in the project's agents folder."
        ),
        lifespan=lifespan,
    )
    app.state.container = container
    register_exception_handlers(app)
    app.include_router(router)
    return app


app = create_app()
