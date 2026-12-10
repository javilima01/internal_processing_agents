"""HTTP request/response models."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.application.ports.agent_catalog import AgentDescriptor
from app.domain.models import AgentRun, AgentStatus


class StartAgentRequest(BaseModel):
    """Parameters passed to the selected agent.

    Generic ``run`` agents receive this dictionary unchanged. LangGraph
    ``BaseAgent`` subclasses accept ``message``/``input``/``prompt`` plus
    optional ``thread_id``, ``config`` and ``context`` keys.
    """

    model_config = ConfigDict(extra="forbid")

    parameters: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Agent-specific parameters. For BaseAgent/LangGraph agents use "
            "{'message': '...'} plus optional thread_id, config and context."
        ),
    )


class RedirectAgentRequest(BaseModel):
    """A new instruction delivered to a running agent."""

    model_config = ConfigDict(extra="forbid")

    instruction: str = Field(
        min_length=1,
        max_length=20_000,
        description="The new instruction for the running agent.",
    )

    @field_validator("instruction")
    @classmethod
    def _strip_instruction(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("instruction must not be blank")
        return cleaned


class RedirectInstructionResponse(BaseModel):
    instruction: str
    requested_at: datetime


class AgentRunResponse(BaseModel):
    """Current state of an agent run."""

    id: str = Field(description="Run id used by the status/stop/redirect endpoints.")
    agent: str = Field(description="Name of the agent that was started.")
    status: AgentStatus
    parameters: dict[str, Any]
    result: Any | None = None
    error: str | None = None
    redirects: list[RedirectInstructionResponse] = Field(default_factory=list)
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None

    @classmethod
    def from_domain(cls, run: AgentRun) -> AgentRunResponse:
        return cls(
            id=run.id,
            agent=run.agent_name,
            status=run.status,
            parameters=run.parameters,
            result=run.result,
            error=run.error,
            redirects=[
                RedirectInstructionResponse(
                    instruction=redirect.instruction,
                    requested_at=redirect.requested_at,
                )
                for redirect in run.redirects
            ],
            created_at=run.created_at,
            started_at=run.started_at,
            finished_at=run.finished_at,
        )


class AgentSummaryResponse(BaseModel):
    """An agent available in the agents folder."""

    name: str
    description: str | None = None
    source: str

    @classmethod
    def from_descriptor(cls, descriptor: AgentDescriptor) -> AgentSummaryResponse:
        return cls(
            name=descriptor.name,
            description=descriptor.description,
            source=descriptor.source,
        )


class HealthResponse(BaseModel):
    status: str
