"""General-purpose internal support agent."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..tools import ALL_TOOLS
from .base import BaseAgent
from .prompts import TEMPLATES_DIR, build_system_prompt, load_prompt_templates


class DefaultAgent(BaseAgent):
    """Handle HR, IT and Procurement requests with every registered tool.

    The system prompt is assembled from the YAML fragments in
    ``src/templates``. The tool catalogue is generated from the live
    ``ALL_TOOLS`` list, so tool descriptions never need to be duplicated in
    YAML.
    """

    name = "default"
    description = (
        "General internal-support agent that handles HR, IT and Procurement "
        "requests and selects tools dynamically."
    )
    tools = ALL_TOOLS

    def __init__(
        self,
        *,
        templates_dir: Path | str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.templates_dir = (
            Path(templates_dir) if templates_dir is not None else TEMPLATES_DIR
        )

    def get_system_prompt(self) -> str:
        """Build the prompt from YAML templates plus the live tool catalogue."""
        templates = load_prompt_templates(self.templates_dir)
        return build_system_prompt(templates, self.get_tools())


__all__ = ["DefaultAgent"]
