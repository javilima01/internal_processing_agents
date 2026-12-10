"""Aggregated tool registry.

Each domain package exposes its own ``TOOLS`` list of native LangChain tools.
Those lists can be assigned straight to ``BaseAgent.tools``; the registry is
only needed when tools must be looked up by name (e.g. by the email router).
"""

from __future__ import annotations

from ..base import Tool, ToolRegistry
from .hr import TOOLS as HR_TOOLS
from .it import TOOLS as IT_TOOLS
from .procurement import TOOLS as PROCUREMENT_TOOLS

TOOLS_BY_NAMESPACE: dict[str, list[Tool]] = {
    "hr": HR_TOOLS,
    "it": IT_TOOLS,
    "procurement": PROCUREMENT_TOOLS,
}

ALL_TOOLS: list[Tool] = [*HR_TOOLS, *IT_TOOLS, *PROCUREMENT_TOOLS]
REGISTRY = ToolRegistry(ALL_TOOLS)


def schemas_for(namespace: str | None = None) -> list[dict]:
    """Return OpenAI-compatible tool schemas, optionally for one namespace."""
    return REGISTRY.schemas(namespace)


def langchain_tools(namespace: str | None = None) -> list[Tool]:
    """Return the native LangChain tools, optionally for one namespace.

    Kept as a convenience alias; the objects are already ``BaseTool`` instances,
    so ``TOOLS_BY_NAMESPACE[namespace]`` can be used directly.
    """
    return REGISTRY.tools(namespace)


__all__ = [
    "ALL_TOOLS",
    "REGISTRY",
    "TOOLS_BY_NAMESPACE",
    "langchain_tools",
    "schemas_for",
]
