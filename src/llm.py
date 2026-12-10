"""Minimal environment-configured LLM client.

Reads the same ``AGENT_*`` variables as the agent layer, so a single prompt can
be sent without building a full agent:

    from src.llm import LLM

    llm = LLM()
    answer = llm.ask("Summarise this email: ...")

Required environment variable:
    AGENT_MODEL: Model string accepted by ``init_chat_model``, for example
        ``openai:gpt-5.5``.

Optional environment variables:
    AGENT_API_KEY, AGENT_BASE_URL, AGENT_TEMPERATURE, AGENT_MAX_TOKENS,
    AGENT_TIMEOUT and AGENT_MAX_RETRIES.

A project-root ``.env`` file is loaded automatically at import time.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

load_dotenv()


class LLM:
    """Simple chat client configured from ``.env`` / the environment.

    Args:
        model: A model string (``"provider:model"``) or an existing
            ``BaseChatModel``. Defaults to ``AGENT_MODEL``.
        api_key: API key. Defaults to ``AGENT_API_KEY``.
        base_url: OpenAI-compatible endpoint. Defaults to ``AGENT_BASE_URL``.
        temperature: Sampling temperature. Defaults to ``AGENT_TEMPERATURE``.
        max_tokens: Output-token limit. Defaults to ``AGENT_MAX_TOKENS``.
        timeout: Request timeout in seconds. Defaults to ``AGENT_TIMEOUT``.
        max_retries: Retry count. Defaults to ``AGENT_MAX_RETRIES``.
        system_prompt: Optional default system message for every prompt.
        model_options: Extra keyword arguments passed to ``init_chat_model``.

    Raises:
        ValueError: If no model is configured or a numeric variable is invalid.
    """

    def __init__(
        self,
        *,
        model: str | BaseChatModel | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        system_prompt: str | None = None,
        model_options: Mapping[str, Any] | None = None,
    ) -> None:
        self.system_prompt = system_prompt

        resolved_model = model or _getenv_str("AGENT_MODEL")
        if resolved_model is None:
            raise ValueError(
                "No model configured. Set AGENT_MODEL in the environment or "
                ".env file, or pass model=... to LLM()."
            )

        options: dict[str, Any] = {
            "api_key": api_key or _getenv_str("AGENT_API_KEY"),
            "base_url": base_url or _getenv_str("AGENT_BASE_URL"),
            "temperature": (
                temperature
                if temperature is not None
                else _getenv_float("AGENT_TEMPERATURE")
            ),
            "max_tokens": (
                max_tokens
                if max_tokens is not None
                else _getenv_int("AGENT_MAX_TOKENS")
            ),
            "timeout": (
                timeout
                if timeout is not None
                else _getenv_float("AGENT_TIMEOUT")
            ),
            "max_retries": (
                max_retries
                if max_retries is not None
                else _getenv_int("AGENT_MAX_RETRIES")
            ),
        }
        options = {key: value for key, value in options.items() if value is not None}
        options.update(model_options or {})

        if isinstance(resolved_model, BaseChatModel):
            self.model = resolved_model
        else:
            self.model = init_chat_model(resolved_model, **options)

    def ask(self, prompt: str, *, system_prompt: str | None = None) -> str:
        """Send a single prompt and return the model's reply as text.

        Args:
            prompt: User message to send.
            system_prompt: Per-call system message. Falls back to the
                ``system_prompt`` passed to the constructor.
        """
        messages: list[BaseMessage] = []
        system = system_prompt if system_prompt is not None else self.system_prompt
        if system:
            messages.append(SystemMessage(content=system))
        messages.append(HumanMessage(content=prompt))

        return self._content_to_text(self.model.invoke(messages))

    @staticmethod
    def _content_to_text(message: AIMessage) -> str:
        """Flatten string or content-block responses into plain text."""
        content = message.content
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for block in content:
                if isinstance(block, str):
                    parts.append(block)
                elif isinstance(block, dict):
                    text = block.get("text")
                    if isinstance(text, str):
                        parts.append(text)
                else:
                    text = getattr(block, "text", None)
                    if isinstance(text, str):
                        parts.append(text)
            return "".join(parts)
        return str(content)


def _getenv_str(name: str) -> str | None:
    """Return a stripped environment value, or ``None`` when empty."""
    value = os.getenv(name)
    return value.strip() if value and value.strip() else None


def _getenv_float(name: str) -> float | None:
    value = _getenv_str(name)
    if value is None:
        return None
    try:
        return float(value)
    except ValueError as exc:
        raise ValueError(
            f"Environment variable {name!r} must be a number, got {value!r}."
        ) from exc


def _getenv_int(name: str) -> int | None:
    value = _getenv_str(name)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(
            f"Environment variable {name!r} must be an integer, got {value!r}."
        ) from exc


__all__ = ["LLM"]
