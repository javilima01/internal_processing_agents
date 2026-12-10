"""In-memory implementation of the run repository.

State intentionally lives only for the lifetime of the process. Replacing this
adapter with a database does not require changes in the application layer.
"""

from __future__ import annotations

import asyncio

from app.application.ports.agent_run_repository import AgentRunRepositoryPort
from app.domain.models import AgentRun


class InMemoryAgentRunRepository(AgentRunRepositoryPort):
    def __init__(self) -> None:
        self._runs: dict[str, AgentRun] = {}
        self._lock = asyncio.Lock()

    async def save(self, run: AgentRun) -> None:
        async with self._lock:
            self._runs[run.id] = run

    async def get(self, run_id: str) -> AgentRun | None:
        async with self._lock:
            return self._runs.get(run_id)
