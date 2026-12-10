"""Map expected application/domain failures to HTTP responses."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.domain.errors import (
    AgentExecutionError,
    AgentLoadError,
    AgentNotFoundError,
    AgentNotRunningError,
    AgentRedirectNotSupportedError,
    AgentRunNotFoundError,
    DomainError,
)

logger = logging.getLogger(__name__)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def _handle_domain_error(_request: Request, exc: DomainError) -> JSONResponse:
        status_code = _status_code_for(exc)
        if status_code >= 500:
            logger.error("Domain error: %s", exc)
        return JSONResponse(
            status_code=status_code,
            content={"detail": str(exc)},
        )


def _status_code_for(exc: DomainError) -> int:
    if isinstance(exc, (AgentNotFoundError, AgentRunNotFoundError)):
        return 404
    if isinstance(exc, AgentLoadError):
        return 422
    if isinstance(exc, (AgentNotRunningError, AgentRedirectNotSupportedError)):
        return 409
    if isinstance(exc, AgentExecutionError):
        return 500
    return 400
