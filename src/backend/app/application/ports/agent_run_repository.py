"""Port for storing agent runs."""

from __future__ import annotations

from typing import Protocol

from app.domain.models import AgentRun


class AgentRunRepositoryPort(Protocol):
    """Persist and retrieve agent runs.

    The interface is async so a database adapter can replace the in-memory
    implementation without touching the application layer.
    """

    async def save(self, run: AgentRun) -> None:
        """Insert or update a run."""
        ...

    async def get(self, run_id: str) -> AgentRun | None:
        """Return a run or ``None`` when it does not exist."""
        ...
