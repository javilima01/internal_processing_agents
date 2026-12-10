"""Domain entities for agent runs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from app.domain.errors import AgentNotRunningError


def _utcnow() -> datetime:
    return datetime.now(UTC)


class AgentStatus(StrEnum):
    """Lifecycle of an agent run."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass(frozen=True, slots=True)
class RedirectInstruction:
    """A new instruction accepted while an agent was running."""

    instruction: str
    requested_at: datetime


@dataclass(slots=True)
class AgentRun:
    """A single execution of an agent.

    The entity owns its own state transitions so application services and
    adapters cannot put a run into an inconsistent state.
    """

    id: str
    agent_name: str
    parameters: dict[str, Any]
    status: AgentStatus = AgentStatus.PENDING
    result: Any | None = None
    error: str | None = None
    created_at: datetime = field(default_factory=_utcnow)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    redirects: list[RedirectInstruction] = field(default_factory=list)

    @classmethod
    def create(cls, *, agent_name: str, parameters: dict[str, Any]) -> AgentRun:
        return cls(
            id=str(uuid4()),
            agent_name=agent_name,
            parameters=dict(parameters),
            created_at=_utcnow(),
        )

    @property
    def is_terminal(self) -> bool:
        return self.status in {
            AgentStatus.COMPLETED,
            AgentStatus.FAILED,
            AgentStatus.STOPPED,
        }

    @property
    def is_running(self) -> bool:
        return self.status is AgentStatus.RUNNING

    def mark_running(self) -> None:
        if self.status is AgentStatus.PENDING:
            self.status = AgentStatus.RUNNING
            self.started_at = _utcnow()

    def mark_completed(self, result: Any) -> None:
        if self.status is AgentStatus.RUNNING:
            self.status = AgentStatus.COMPLETED
            self.result = result
            self.finished_at = _utcnow()

    def mark_failed(self, error: str) -> None:
        if not self.is_terminal:
            self.status = AgentStatus.FAILED
            self.error = error
            self.finished_at = _utcnow()

    def mark_stopped(self) -> None:
        if not self.is_terminal:
            self.status = AgentStatus.STOPPED
            self.finished_at = _utcnow()

    def add_redirect(self, instruction: str) -> None:
        if not self.is_running:
            raise AgentNotRunningError(self.id, self.status.value)
        self.redirects.append(
            RedirectInstruction(instruction=instruction, requested_at=_utcnow())
        )
