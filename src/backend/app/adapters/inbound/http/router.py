"""HTTP routes for the agent control plane."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.adapters.inbound.http.dependencies import get_agent_service
from app.adapters.inbound.http.schemas import (
    AgentRunResponse,
    AgentSummaryResponse,
    HealthResponse,
    RedirectAgentRequest,
    StartAgentRequest,
)
from app.application.services import AgentService

router = APIRouter()


@router.get(
    "/health",
    response_model=HealthResponse,
    tags=["system"],
    summary="Health check",
)
async def health() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get(
    "/agents",
    response_model=list[AgentSummaryResponse],
    tags=["agents"],
    summary="List available agents",
)
async def list_agents(
    service: AgentService = Depends(get_agent_service),
) -> list[AgentSummaryResponse]:
    return [
        AgentSummaryResponse.from_descriptor(descriptor)
        for descriptor in service.list_agents()
    ]


@router.post(
    "/agents/{agent_name}/start",
    response_model=AgentRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["agents"],
    summary="Start an agent",
)
async def start_agent(
    agent_name: str,
    body: StartAgentRequest | None = None,
    service: AgentService = Depends(get_agent_service),
) -> AgentRunResponse:
    if not agent_name.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="agent_name must not be blank",
        )
    parameters = body.parameters if body is not None else {}
    run = await service.start_agent(agent_name, parameters)
    return AgentRunResponse.from_domain(run)


@router.get(
    "/agents/{run_id}/status",
    response_model=AgentRunResponse,
    tags=["agents"],
    summary="Get the status of an agent run",
)
async def get_agent_status(
    run_id: str,
    service: AgentService = Depends(get_agent_service),
) -> AgentRunResponse:
    run = await service.get_run(run_id)
    return AgentRunResponse.from_domain(run)


@router.post(
    "/agents/{run_id}/stop",
    response_model=AgentRunResponse,
    tags=["agents"],
    summary="Stop an agent run",
)
async def stop_agent(
    run_id: str,
    service: AgentService = Depends(get_agent_service),
) -> AgentRunResponse:
    run = await service.stop_agent(run_id)
    return AgentRunResponse.from_domain(run)


@router.post(
    "/agents/{run_id}/redirect",
    response_model=AgentRunResponse,
    tags=["agents"],
    summary="Redirect a running agent",
)
async def redirect_agent(
    run_id: str,
    body: RedirectAgentRequest,
    service: AgentService = Depends(get_agent_service),
) -> AgentRunResponse:
    run = await service.redirect_agent(run_id, body.instruction)
    return AgentRunResponse.from_domain(run)
