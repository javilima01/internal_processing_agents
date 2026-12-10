"""Composition root: wire ports to adapters."""

from __future__ import annotations

from dataclasses import dataclass

from app.adapters.outbound.agents import FileSystemAgentCatalog
from app.adapters.outbound.persistence import InMemoryAgentRunRepository
from app.adapters.outbound.runtime import AsyncioAgentExecutor
from app.application.ports.agent_catalog import AgentCatalogPort
from app.application.ports.agent_executor import AgentExecutorPort
from app.application.ports.agent_run_repository import AgentRunRepositoryPort
from app.application.services import AgentService
from app.config import Settings


@dataclass(slots=True)
class Container:
    settings: Settings
    catalog: AgentCatalogPort
    run_repository: AgentRunRepositoryPort
    executor: AgentExecutorPort
    agent_service: AgentService


def build_container(settings: Settings) -> Container:
    catalog = FileSystemAgentCatalog(settings.agents_dir)
    run_repository = InMemoryAgentRunRepository()
    executor = AsyncioAgentExecutor(run_repository)
    agent_service = AgentService(catalog, run_repository, executor)
    return Container(
        settings=settings,
        catalog=catalog,
        run_repository=run_repository,
        executor=executor,
        agent_service=agent_service,
    )
