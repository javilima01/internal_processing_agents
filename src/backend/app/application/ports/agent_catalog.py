"""Port for discovering and instantiating agents from the agents folder."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from app.application.ports.agent_handle import AgentHandle

AgentFactory = Callable[[], "AgentHandle | Awaitable[AgentHandle]"]


@dataclass(frozen=True, slots=True)
class AgentDescriptor:
    """Public metadata about an agent that can be started."""

    name: str
    description: str | None
    source: str


@dataclass(frozen=True, slots=True)
class ResolvedAgent:
    """An agent descriptor plus a way to create an isolated instance."""

    name: str
    description: str | None
    source: str
    factory: AgentFactory


class AgentCatalogPort(Protocol):
    """Resolve agent names to runnable agent instances."""

    def list_agents(self) -> list[AgentDescriptor]:
        """Return every usable agent, sorted by name."""
        ...

    def resolve(self, name: str) -> ResolvedAgent:
        """Return the agent registered under ``name`` or raise AgentNotFoundError."""
        ...
