"""Outbound adapter for agents stored in the agents folder."""

from app.adapters.outbound.agents.filesystem_agent_catalog import (
    FileSystemAgentCatalog,
)

__all__ = ["FileSystemAgentCatalog"]
