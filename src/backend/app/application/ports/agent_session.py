"""Control channel exposed to agents while they run."""

from __future__ import annotations

from typing import Protocol


class AgentSession(Protocol):
    """A small channel used to deliver redirect instructions to an agent.

    Generic agents that want redirect support can accept a ``session`` argument
    in their ``run`` method and either await :meth:`receive_instruction` or poll
    :meth:`drain_instructions` from synchronous code. Agents may ignore the
    session entirely.
    """

    @property
    def is_closed(self) -> bool:
        """Whether the run has finished or was stopped."""
        ...

    async def receive_instruction(self) -> str | None:
        """Wait for the next instruction, or return ``None`` when closed."""
        ...

    def drain_instructions(self) -> list[str]:
        """Return all currently queued instructions without waiting."""
        ...

    def send_instruction(self, instruction: str) -> None:
        """Queue a new instruction for the agent."""
        ...

    def close(self) -> None:
        """Wake any waiter and reject future instructions."""
        ...
