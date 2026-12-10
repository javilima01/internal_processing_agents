"""Prompt template loading and dynamic tool catalogues for agents.

Prompt content lives in ``src/templates/*.yaml``. Each file is a mapping with:

``name``
    Unique template name. Defaults to the file stem.
``order``
    Optional integer; lower values are concatenated first.
``prompt``
    The system-prompt fragment. ``system_prompt`` is accepted as an alias.

Tool descriptions are deliberately not stored in YAML. They are rendered from
the actual registered tools so the prompt always matches the tool schemas the
model receives.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from langchain_core.tools import BaseTool

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
"""Directory containing the project's YAML prompt fragments."""


class PromptTemplateError(ValueError):
    """Raised when a prompt template is missing or malformed."""


@dataclass(frozen=True, slots=True)
class PromptTemplate:
    """One validated YAML prompt fragment."""

    name: str
    prompt: str
    order: int = 0
    path: Path | None = None


def load_prompt_template(path: Path | str) -> PromptTemplate:
    """Load and validate a single YAML prompt template."""
    path = Path(path)
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PromptTemplateError(
            f"Could not read prompt template {path}: {exc}"
        ) from exc

    try:
        data: Any = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise PromptTemplateError(
            f"Invalid YAML in prompt template {path}: {exc}"
        ) from exc

    if not isinstance(data, dict):
        raise PromptTemplateError(
            f"Prompt template {path} must contain a YAML mapping."
        )

    prompt = data.get("prompt", data.get("system_prompt"))
    if not isinstance(prompt, str) or not prompt.strip():
        raise PromptTemplateError(
            f"Prompt template {path} must define a non-empty 'prompt' string."
        )

    name = data.get("name", path.stem)
    if not isinstance(name, str) or not name.strip():
        raise PromptTemplateError(
            f"Prompt template {path} has an invalid 'name' value."
        )

    order = data.get("order", 0)
    if isinstance(order, bool) or not isinstance(order, int):
        raise PromptTemplateError(
            f"Prompt template {path} has an invalid 'order' value; expected an integer."
        )

    return PromptTemplate(
        name=name.strip(),
        prompt=prompt.strip(),
        order=order,
        path=path,
    )


def load_prompt_templates(
    directory: Path | str = TEMPLATES_DIR,
) -> list[PromptTemplate]:
    """Load every ``*.yaml``/``*.yml`` template in ``directory``.

    Templates are returned in ``order`` then name order.
    """
    directory = Path(directory)
    paths = sorted((*directory.glob("*.yaml"), *directory.glob("*.yml")))
    if not paths:
        raise PromptTemplateError(f"No YAML prompt templates found in {directory}.")

    templates = [load_prompt_template(path) for path in paths]
    seen: set[str] = set()
    for template in templates:
        if template.name in seen:
            raise PromptTemplateError(
                f"Duplicate prompt template name {template.name!r} in {directory}."
            )
        seen.add(template.name)

    return sorted(
        templates, key=lambda template: (template.order, template.name.casefold())
    )


def render_tool_catalogue(tools: Sequence[BaseTool]) -> str:
    """Render the registered tools as a prompt section.

    Tools are grouped by their ``namespace`` attribute (falling back to
    ``general``) and keep their registration order. Descriptions come from the
    live tool objects, not from YAML.
    """
    grouped: dict[str, list[BaseTool]] = {}
    for tool in tools:
        namespace = str(getattr(tool, "namespace", "") or "general")
        grouped.setdefault(namespace, []).append(tool)

    lines = [
        "## Available tools",
        "",
        (
            "Use these tools when they match the request. Their argument schemas are "
            "provided by the tool-calling interface; do not invent arguments."
        ),
        "",
    ]

    if not grouped:
        lines.append("No tools are available.")
        return "\n".join(lines)

    for namespace, namespace_tools in grouped.items():
        lines.append(f"### {namespace.upper()}")
        for tool in namespace_tools:
            description = " ".join((tool.description or "").split())
            entry = f"- `{tool.name}`"
            if description:
                entry += f": {description}"
            lines.append(entry)
        lines.append("")

    return "\n".join(lines).strip()


def build_system_prompt(
    templates: Sequence[PromptTemplate],
    tools: Sequence[BaseTool],
) -> str:
    """Combine prompt fragments and a live tool catalogue into one prompt."""
    sections = [template.prompt for template in templates]
    sections.append(render_tool_catalogue(tools))
    return "\n\n".join(section.strip() for section in sections if section.strip())


__all__ = [
    "TEMPLATES_DIR",
    "PromptTemplate",
    "PromptTemplateError",
    "build_system_prompt",
    "load_prompt_template",
    "load_prompt_templates",
    "render_tool_catalogue",
]
