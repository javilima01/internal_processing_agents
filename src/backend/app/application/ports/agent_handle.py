"""The normalized interface the runtime uses to drive an agent.

Outbound adapters wrap the raw objects discovered in the agents folder into
this interface, so the runtime never needs to know whether an agent exposes
``run(parameters)``, ``ainvoke``/``invoke`` (LangGraph) or a custom redirect
hook.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from app.application.ports.agent_session import AgentSession


class AgentHandle(Protocol):
    """A single, isolated instance of an agent."""

    @property
    def supports_redirect(self) -> bool:
        """Whether new instructions can be delivered to this agent."""
        ...

    async def run(self, parameters: Mapping[str, Any], session: AgentSession) -> Any:
        """Execute the agent and return a JSON-friendly result."""
        ...

    async def redirect(self, instruction: str, session: AgentSession) -> None:
        """Deliver a new instruction to the running agent."""
        ...

    async def stop(self) -> None:
        """Best-effort cleanup hook invoked before the task is cancelled."""
        ...
