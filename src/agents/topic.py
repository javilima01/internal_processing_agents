"""Topic-filtered general-purpose internal support agent."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage

from ..llm import LLM
from ..tools import TOOLS_BY_NAMESPACE
from .base import AgentInput, AgentResult, BaseAgent, ToolLike
from .default import DefaultAgent

SUPPORTED_TOPICS: tuple[str, ...] = tuple(TOOLS_BY_NAMESPACE)
"""Tool namespaces that can be selected: ``hr``, ``it`` and ``procurement``."""

_TOPIC_ALIASES: dict[str, str] = {
    "hr": "hr",
    "human resources": "hr",
    "it": "it",
    "information technology": "it",
    "procurement": "procurement",
    "purchasing": "procurement",
}

_CLASSIFIER_PROMPT = """You classify tasks for 5uai's internal support assistant.

Available topics:
- "HR": employee profiles, reporting lines, payroll and invoices
- "IT": devices, system information, updates and reboots
- "procurement": catalogue searches and purchases

Choose every topic the task needs. A task can need one or several topics.
Reply with ONLY a JSON array containing one or more of the strings "HR", "IT"
and "procurement". Examples: ["HR"] or ["IT", "procurement"].
Do not include explanations or any other text."""


class TopicAgent(DefaultAgent):
    """Default-style agent whose tools are limited to the task's topics.

    Before each run the classifier LLM reads the latest task and chooses one or
    more topics. Only tools whose ``namespace`` matches those topics are bound
    to the graph; the same prompt templates as :class:`DefaultAgent` are used,
    with a catalogue rendered from the filtered tools.

    The graph is cached for the current topic set and rebuilt only when the
    classification changes. Rebuilds keep the same checkpointer, so conversation
    state is preserved.

    Example:
        ``TopicAgent().chat("What is Tom Becker's net pay for September?")``
        classifies the task as HR and exposes only the HR tools.
    """

    name = "topic"
    description = (
        "General internal-support agent that classifies each task by topic and "
        "exposes only the HR, IT or Procurement tools it needs."
    )

    def __init__(
        self,
        *,
        classifier: LLM | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._classifier = classifier
        self.active_topics: frozenset[str] = frozenset()

    @property
    def classifier(self) -> LLM:
        """The lazily built LLM used for topic classification."""
        if self._classifier is None:
            self._classifier = LLM(
                model=self.model,
                api_key=self.api_key,
                base_url=self.base_url,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                timeout=self.timeout,
                max_retries=self.max_retries,
                model_options=self.model_options,
            )
        return self._classifier

    @classifier.setter
    def classifier(self, value: LLM) -> None:
        self._classifier = value

    @classmethod
    def parse_topics(cls, response: str) -> frozenset[str]:
        """Parse a classifier response into normalized topic names.

        JSON arrays are preferred, but compact replies such as ``"HR, IT"``
        are accepted too. Unknown or empty responses yield an empty set, which
        means "do not filter" (all tools remain available).
        """
        raw = (response or "").strip()
        if not raw:
            return frozenset()

        values: list[str] | None = None
        candidates = [raw]
        array = re.search(r"\[[^\]]*\]", raw, re.DOTALL)
        if array:
            candidates.insert(0, array.group(0))

        for candidate in candidates:
            try:
                data = json.loads(candidate)
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(data, str):
                values = [data]
            elif isinstance(data, list):
                values = [item for item in data if isinstance(item, str)]
            if values is not None:
                break

        if values is None:
            values = re.split(
                r"[,;/&+]|\band\b|\bor\b",
                raw,
                flags=re.IGNORECASE,
            )

        topics: set[str] = set()
        for value in values:
            normalized = " ".join(value.replace("_", " ").lower().split())
            normalized = normalized.strip(" .'\"`!?:()[]{}")
            alias = _TOPIC_ALIASES.get(normalized)
            if alias is not None:
                topics.add(alias)
                continue

            # Accept replies that wrap a topic in surrounding prose. Match "IT"
            # case-sensitively here so the English pronoun "it" does not add
            # the IT tools; compact forms such as "HR and IT" are handled
            # exactly by the token pass above.
            for name, namespace in _TOPIC_ALIASES.items():
                if name == "it":
                    pattern = r"(?<![A-Za-z])IT(?![A-Za-z])"
                    haystack = value
                else:
                    pattern = rf"(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])"
                    haystack = normalized
                if re.search(pattern, haystack):
                    topics.add(namespace)

        return frozenset(topics)

    def classify_topics(self, task: str) -> frozenset[str]:
        """Ask the classifier LLM which topics the task needs."""
        if not task.strip():
            return frozenset()
        response = self.classifier.ask(
            f"Task:\n{task.strip()}",
            system_prompt=_CLASSIFIER_PROMPT,
        )
        return self.parse_topics(response)

    def prepare_task(self, input: AgentInput) -> frozenset[str]:
        """Classify the task and invalidate the cached graph if needed.

        Returns the active topic set. Inputs without text (``None``, a
        ``Command`` or an empty state) keep the current selection, which keeps
        interrupt/resume flows working.
        """
        task = self._task_text(input)
        if task.strip():
            self._set_active_topics(self.classify_topics(task))
        return self.active_topics

    def invoke(self, input: AgentInput, **kwargs: Any) -> AgentResult:
        """Classify the task, then run the topic-filtered graph."""
        self.prepare_task(input)
        return super().invoke(input, **kwargs)

    async def ainvoke(self, input: AgentInput, **kwargs: Any) -> AgentResult:
        """Async version of :meth:`invoke`."""
        await asyncio.to_thread(self.prepare_task, input)
        return await super().ainvoke(input, **kwargs)

    def stream(self, input: AgentInput, **kwargs: Any) -> Iterator[Any]:
        """Classify the task, then stream the topic-filtered graph."""
        self.prepare_task(input)
        return super().stream(input, **kwargs)

    async def astream(self, input: AgentInput, **kwargs: Any) -> AsyncIterator[Any]:
        """Classify the task, then stream the topic-filtered graph asynchronously."""
        await asyncio.to_thread(self.prepare_task, input)
        async for chunk in super().astream(input, **kwargs):
            yield chunk

    def get_tools(self) -> list[ToolLike]:
        """Return all tools, or only those matching the active topics."""
        tools = super().get_tools()
        if not self.active_topics:
            return tools
        return [
            tool
            for tool in tools
            if str(getattr(tool, "namespace", "")).lower() in self.active_topics
        ]

    def _set_active_topics(self, topics: frozenset[str]) -> None:
        selected = frozenset(topic for topic in topics if topic in SUPPORTED_TOPICS)
        if selected == self.active_topics:
            return
        self.active_topics = selected
        # create_agent binds tools at build time, so a changed topic set needs a
        # fresh graph. The checkpointer is shared, preserving conversation state.
        self._graph = None

    @staticmethod
    def _task_text(input: AgentInput) -> str:
        """Extract the current task text from any supported agent input."""
        if isinstance(input, str):
            return input
        if isinstance(input, BaseMessage):
            return BaseAgent._content_to_text(input.content)
        if isinstance(input, dict):
            messages = input.get("messages")
            return TopicAgent._task_text(messages) if messages else ""
        if isinstance(input, Sequence) and not isinstance(input, (str, bytes)):
            messages = [
                message for message in input if isinstance(message, BaseMessage)
            ]
            if not messages:
                return ""
            humans = [m for m in messages if isinstance(m, HumanMessage)]
            message = humans[-1] if humans else messages[-1]
            return BaseAgent._content_to_text(message.content)
        return ""


__all__ = ["SUPPORTED_TOPICS", "TopicAgent"]
