"""Port for executing and controlling agent runs."""

from __future__ import annotations

from typing import Protocol

from app.application.ports.agent_catalog import ResolvedAgent
from app.domain.models import AgentRun


class AgentExecutorPort(Protocol):
    """Start, redirect and stop agent executions.

    Implementations are responsible for keeping the supplied ``AgentRun``
    entity up to date and for cleaning up background work on shutdown.
    """

    async def start(self, run: AgentRun, agent: ResolvedAgent) -> None:
        """Launch ``run`` in the background."""
        ...

    async def stop(self, run: AgentRun) -> None:
        """Stop a running execution."""
        ...

    async def redirect(self, run: AgentRun, instruction: str) -> None:
        """Deliver a new instruction to a running execution."""
        ...

    async def shutdown(self) -> None:
        """Stop every execution still tracked by the executor."""
        ...
