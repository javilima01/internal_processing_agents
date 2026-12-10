"""Use cases for starting and controlling agents."""

from __future__ import annotations

from typing import Any

from app.application.ports.agent_catalog import AgentCatalogPort, AgentDescriptor
from app.application.ports.agent_executor import AgentExecutorPort
from app.application.ports.agent_run_repository import AgentRunRepositoryPort
from app.domain.errors import AgentNotRunningError, AgentRunNotFoundError
from app.domain.models import AgentRun


class AgentService:
    """Coordinates the catalog, the run store and the executor."""

    def __init__(
        self,
        catalog: AgentCatalogPort,
        runs: AgentRunRepositoryPort,
        executor: AgentExecutorPort,
    ) -> None:
        self._catalog = catalog
        self._runs = runs
        self._executor = executor

    def list_agents(self) -> list[AgentDescriptor]:
        return self._catalog.list_agents()

    async def start_agent(
        self, agent_name: str, parameters: dict[str, Any]
    ) -> AgentRun:
        # Resolve first so an unknown/broken agent cannot create an orphan run.
        agent = self._catalog.resolve(agent_name)
        run = AgentRun.create(agent_name=agent.name, parameters=parameters)
        await self._runs.save(run)
        await self._executor.start(run, agent)
        return run

    async def get_run(self, run_id: str) -> AgentRun:
        run = await self._runs.get(run_id)
        if run is None:
            raise AgentRunNotFoundError(run_id)
        return run

    async def stop_agent(self, run_id: str) -> AgentRun:
        run = await self.get_run(run_id)
        if run.is_terminal:
            raise AgentNotRunningError(run_id, run.status.value)
        await self._executor.stop(run)
        return run

    async def redirect_agent(self, run_id: str, instruction: str) -> AgentRun:
        run = await self.get_run(run_id)
        if not run.is_running:
            raise AgentNotRunningError(run_id, run.status.value)
        await self._executor.redirect(run, instruction)
        return run
