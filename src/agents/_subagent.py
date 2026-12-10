"""Focused subagents used by the orchestrator.

These agents are intentionally narrow: each one receives a single domain's
tools and a shorter, worker-oriented prompt. They are internal implementation
details, so this module is private and is not discovered as a top-level agent
by the backend catalog.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel

from ..tools import TOOLS_BY_NAMESPACE
from .base import BaseAgent, ToolLike
from .prompts import (
    TEMPLATES_DIR,
    build_system_prompt,
    load_prompt_template,
    load_prompt_templates,
)


@dataclass(frozen=True, slots=True)
class SubAgentSpec:
    """Static configuration for a default domain subagent."""

    namespace: str
    name: str
    description: str
    tools: Sequence[ToolLike]


DEFAULT_SUBAGENT_SPECS: tuple[SubAgentSpec, ...] = (
    SubAgentSpec(
        namespace="hr",
        name="hr",
        description=(
            "HR specialist for employee profiles, reporting structure, payroll "
            "status and invoice delivery."
        ),
        tools=TOOLS_BY_NAMESPACE["hr"],
    ),
    SubAgentSpec(
        namespace="it",
        name="it",
        description=(
            "IT specialist for device information, system health, update "
            "guidance and simulated reboots."
        ),
        tools=TOOLS_BY_NAMESPACE["it"],
    ),
    SubAgentSpec(
        namespace="procurement",
        name="procurement",
        description=(
            "Procurement specialist for catalogue searches and mock purchase orders."
        ),
        tools=TOOLS_BY_NAMESPACE["procurement"],
    ),
)

_SPECS_BY_NAMESPACE = {spec.namespace: spec for spec in DEFAULT_SUBAGENT_SPECS}


class SubAgent(BaseAgent):
    """A focused worker with one domain's tools and prompt."""

    def __init__(
        self,
        *,
        namespace: str,
        tools: Sequence[ToolLike] | None = None,
        name: str | None = None,
        description: str | None = None,
        templates_dir: Path | str | None = None,
        **kwargs: Any,
    ) -> None:
        spec = _SPECS_BY_NAMESPACE.get(namespace)
        if spec is None:
            raise ValueError(
                f"Unknown subagent namespace {namespace!r}. "
                f"Expected one of: {', '.join(_SPECS_BY_NAMESPACE)}."
            )

        self.namespace = namespace
        self.templates_dir = (
            Path(templates_dir) if templates_dir is not None else TEMPLATES_DIR
        )
        kwargs.setdefault("use_memory", False)
        super().__init__(
            name=name or spec.name,
            description=description or spec.description,
            tools=tools if tools is not None else spec.tools,
            **kwargs,
        )

    def get_system_prompt(self) -> str:
        """Assemble the worker prompt, domain prompt and live tool catalogue."""
        worker_templates = load_prompt_templates(self.templates_dir / "subagent")
        domain_template = load_prompt_template(
            self.templates_dir / f"{self.namespace}.yaml"
        )
        return build_system_prompt(
            [*worker_templates, domain_template],
            self.get_tools(),
        )


def create_default_subagents(
    *,
    model: str | BaseChatModel | None = None,
    templates_dir: Path | str | None = None,
) -> dict[str, SubAgent]:
    """Build one focused subagent per default domain."""
    return {
        spec.namespace: SubAgent(
            namespace=spec.namespace,
            tools=spec.tools,
            templates_dir=templates_dir,
            model=model,
        )
        for spec in DEFAULT_SUBAGENT_SPECS
    }


__all__ = [
    "DEFAULT_SUBAGENT_SPECS",
    "SubAgent",
    "SubAgentSpec",
    "create_default_subagents",
]
