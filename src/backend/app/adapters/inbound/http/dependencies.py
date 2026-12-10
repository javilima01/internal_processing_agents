"""FastAPI dependency wiring."""

from __future__ import annotations

from fastapi import Depends, Request

from app.application.services import AgentService
from app.bootstrap import Container


def get_container(request: Request) -> Container:
    return request.app.state.container


def get_agent_service(
    container: Container = Depends(get_container),
) -> AgentService:
    return container.agent_service
