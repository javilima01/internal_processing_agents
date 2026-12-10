"""Complexity-routed general-purpose internal support agent.

The router asks a classifier LLM to label the incoming task as ``low``,
``medium`` or ``high`` complexity before running the normal
:class:`~src.agents.default.DefaultAgent` graph. The selected complexity
determines which chat model the agent uses:

========  ===========================
low       ``claude-haiku-5-5``
medium    ``claude-sonnet-5-5``
high      ``claude-opus-5-5``
========  ===========================

Example:
    ``RouterAgent().chat("What is Tom Becker's net pay for September?")``
    classifies the task and runs the default agent with the matching model.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from typing import Any

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage

from ..llm import LLM
from .base import AgentInput, AgentResult, BaseAgent
from .default import DefaultAgent

SUPPORTED_COMPLEXITIES: tuple[str, ...] = ("low", "medium", "high")
"""Complexity levels understood by :class:`RouterAgent`."""

COMPLEXITY_MODELS: dict[str, str] = {
    "low": "claude-haiku-5-5",
    "medium": "claude-sonnet-5-5",
    "high": "claude-opus-5-5",
}
"""Default model used for each complexity level."""

_CLASSIFIER_PROMPT = """You classify tasks for 5uai's internal support assistant.

Choose exactly one complexity level:
- "low": a straightforward request that needs one tool call or a short answer.
- "medium": several dependent tool calls, combining two domains, or resolving
  an invalid or ambiguous request.
- "high": a long multi-step request that needs planning across domains, many
  dependent actions, or careful handling of conflicting constraints.

Reply with ONLY one lowercase word: low, medium, or high.
Do not include explanations or any other text."""

_COMPLEXITY_ALIASES = {
    "low": "low",
    "simple": "low",
    "easy": "low",
    "trivial": "low",
    "straightforward": "low",
    "medium": "medium",
    "moderate": "medium",
    "normal": "medium",
    "intermediate": "medium",
    "high": "high",
    "complex": "high",
    "hard": "high",
    "difficult": "high",
    "advanced": "high",
}


class RouterAgent(DefaultAgent):
    """Default agent that selects its model from the task's complexity.

    The classifier uses :class:`~src.llm.LLM` and runs before every task. The
    graph itself is a regular :class:`DefaultAgent`: same prompts, tools and
    checkpointer. It is rebuilt only when the complexity changes, so
    conversation state is preserved across model switches.

    Args:
        classifier: Optional classifier client. Any object exposing the same
            ``ask(prompt, *, system_prompt=None)`` interface as ``LLM`` works.
        classifier_model: Optional model for the classifier. Defaults to the
            agent's ``model``, then to the low-complexity model.
        complexity_models: Optional overrides for the complexity-to-model map.
            Values may be model strings or ``BaseChatModel`` instances.
        **kwargs: Forwarded to :class:`DefaultAgent`.

    A ``BaseChatModel`` passed through ``model=...`` is treated as an explicit
    override for every complexity level, which is useful for tests. Model
    strings passed through ``model=...`` are only used by the classifier; the
    graph still follows the complexity map.
    """

    name = "router"
    description = (
        "General internal-support agent that classifies each task as low, "
        "medium or high complexity and runs the default agent with a matching "
        "Claude model."
    )

    complexity_models: Mapping[str, str | BaseChatModel] = COMPLEXITY_MODELS
    classifier_model: str | BaseChatModel | None = None
    fallback_complexity: str = "medium"
    classifier_system_prompt: str = _CLASSIFIER_PROMPT

    def __init__(
        self,
        *,
        classifier: LLM | Any | None = None,
        classifier_model: str | BaseChatModel | None = None,
        complexity_models: Mapping[str, str | BaseChatModel] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        cls = type(self)
        self._base_model = self.model

        models = dict(getattr(cls, "complexity_models", COMPLEXITY_MODELS) or {})
        if complexity_models is not None:
            models.update(complexity_models)
        self.complexity_models = self._validate_complexity_models(models)

        if classifier_model is not None:
            self.classifier_model = classifier_model

        self._classifier = classifier
        self.active_complexity: str | None = None

    # ------------------------------------------------------------------
    # Classifier
    # ------------------------------------------------------------------
    @property
    def classifier(self) -> LLM:
        """The lazily built LLM used for complexity classification."""
        if self._classifier is None:
            model = (
                self.classifier_model
                or self._base_model
                or self.complexity_models["low"]
            )
            self._classifier = LLM(
                model=model,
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
    def classifier(self, value: LLM | Any) -> None:
        self._classifier = value

    @classmethod
    def parse_complexity(cls, response: str) -> str:
        """Parse a classifier response into ``low``, ``medium`` or ``high``.

        JSON objects/arrays and compact replies such as ``"HIGH"`` or
        ``"This is moderately complex"`` are accepted. Unrecognized or empty
        responses fall back to :attr:`fallback_complexity`.
        """
        raw = (response or "").strip()
        if not raw:
            return cls.fallback_complexity

        text = raw
        fenced = re.match(
            r"^```[A-Za-z0-9_-]*\s*(.*?)\s*```$",
            text,
            flags=re.DOTALL,
        )
        if fenced:
            text = fenced.group(1).strip()

        candidates = [text]
        structured = re.search(r"\{.*\}|\[.*\]", text, flags=re.DOTALL)
        if structured:
            candidates.insert(0, structured.group(0))

        for candidate in candidates:
            try:
                data = json.loads(candidate)
            except (TypeError, json.JSONDecodeError):
                continue
            for value in cls._json_values(data):
                complexity = cls._normalize_complexity(value)
                if complexity is not None:
                    return complexity

        complexity = cls._normalize_complexity(text)
        if complexity is not None:
            return complexity

        lowered = text.lower()
        for match in re.finditer(r"\b(low|medium|high)\b", lowered):
            return match.group(1)

        for alias, complexity in _COMPLEXITY_ALIASES.items():
            if re.search(rf"\b{re.escape(alias)}\b", lowered):
                return complexity

        return cls.fallback_complexity

    @classmethod
    def _normalize_complexity(cls, value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        normalized = " ".join(value.replace("_", " ").strip().lower().split())
        normalized = normalized.strip(" .'\"`!?:;()[]{}")
        return _COMPLEXITY_ALIASES.get(normalized)

    @staticmethod
    def _json_values(data: Any) -> Iterator[Any]:
        """Yield candidate values from a decoded JSON response."""
        if isinstance(data, str):
            yield data
        elif isinstance(data, Mapping):
            preferred = ("complexity", "level", "difficulty", "label", "result")
            for key in preferred:
                if key in data:
                    yield from RouterAgent._json_values(data[key])
            for key, value in data.items():
                if key not in preferred:
                    yield from RouterAgent._json_values(value)
        elif isinstance(data, Sequence) and not isinstance(data, (str, bytes)):
            for item in data:
                yield from RouterAgent._json_values(item)

    @classmethod
    def _validate_complexity_models(
        cls,
        models: Mapping[str, str | BaseChatModel],
    ) -> dict[str, str | BaseChatModel]:
        validated: dict[str, str | BaseChatModel] = {}
        for raw_complexity, model in models.items():
            complexity = str(raw_complexity).strip().lower()
            if complexity not in SUPPORTED_COMPLEXITIES:
                expected = ", ".join(SUPPORTED_COMPLEXITIES)
                raise ValueError(
                    f"Unknown complexity {raw_complexity!r}. Expected one of: "
                    f"{expected}."
                )
            if isinstance(model, str):
                if not model.strip():
                    raise ValueError(
                        f"The model for {complexity!r} must not be empty."
                    )
                validated[complexity] = model.strip()
            elif isinstance(model, BaseChatModel):
                validated[complexity] = model
            else:
                raise TypeError(
                    f"The model for {complexity!r} must be a string or a "
                    f"BaseChatModel, got {type(model).__name__}."
                )

        missing = [
            complexity
            for complexity in SUPPORTED_COMPLEXITIES
            if complexity not in validated
        ]
        if missing:
            raise ValueError(
                "Missing model(s) for complexity level(s): "
                f"{', '.join(missing)}."
            )
        return validated

    def classify_complexity(self, task: str) -> str:
        """Ask the classifier LLM which complexity level the task has."""
        task = task.strip()
        if not task:
            return self.fallback_complexity
        response = self.classifier.ask(
            f"Task:\n{task}",
            system_prompt=self.classifier_system_prompt,
        )
        return self.parse_complexity(response)

    # ------------------------------------------------------------------
    # Model selection
    # ------------------------------------------------------------------
    def get_model(self) -> str | BaseChatModel | None:
        """Return the model for the active complexity level."""
        if self.active_complexity is None:
            return super().get_model()

        model = self.complexity_models[self.active_complexity]
        if isinstance(model, BaseChatModel):
            return model
        if isinstance(self._base_model, BaseChatModel):
            return self._base_model
        return init_chat_model(model, **self.get_model_options())

    @property
    def selected_model(self) -> str | BaseChatModel | None:
        """The configured model for the active complexity level."""
        if self.active_complexity is None:
            return None
        return self.complexity_models[self.active_complexity]

    # ------------------------------------------------------------------
    # Task preparation and invocation
    # ------------------------------------------------------------------
    def prepare_task(self, input: AgentInput) -> str:
        """Classify the task and invalidate the cached graph if needed.

        Returns the active complexity. Inputs without text (``None``, a
        ``Command`` or an empty state) keep the current selection, which keeps
        interrupt/resume flows working.
        """
        task = self._task_text(input)
        if task.strip():
            self._set_active_complexity(self.classify_complexity(task))
        return self.active_complexity or self.fallback_complexity

    def _set_active_complexity(self, complexity: str) -> None:
        normalized = (
            self._normalize_complexity(complexity) or self.fallback_complexity
        )
        if normalized == self.active_complexity:
            return

        self.active_complexity = normalized
        if self._base_model is None:
            self.model = self.complexity_models[normalized]
        # create_agent binds the model at build time, so a changed complexity
        # needs a fresh graph. The checkpointer is shared, preserving state.
        self._graph = None

    def invoke(self, input: AgentInput, **kwargs: Any) -> AgentResult:
        """Classify the task, then run the default agent with its model."""
        self.prepare_task(input)
        return super().invoke(input, **kwargs)

    async def ainvoke(self, input: AgentInput, **kwargs: Any) -> AgentResult:
        """Async version of :meth:`invoke`."""
        await asyncio.to_thread(self.prepare_task, input)
        return await super().ainvoke(input, **kwargs)

    def stream(self, input: AgentInput, **kwargs: Any) -> Iterator[Any]:
        """Classify the task, then stream the default agent's graph."""
        self.prepare_task(input)
        return super().stream(input, **kwargs)

    async def astream(self, input: AgentInput, **kwargs: Any) -> AsyncIterator[Any]:
        """Classify the task, then stream the graph asynchronously."""
        await asyncio.to_thread(self.prepare_task, input)
        async for chunk in super().astream(input, **kwargs):
            yield chunk

    @staticmethod
    def _task_text(input: AgentInput) -> str:
        """Extract the current task text from any supported agent input."""
        if isinstance(input, str):
            return input
        if isinstance(input, BaseMessage):
            return BaseAgent._content_to_text(input.content)
        if isinstance(input, dict):
            messages = input.get("messages")
            return RouterAgent._task_text(messages) if messages else ""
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


__all__ = [
    "COMPLEXITY_MODELS",
    "SUPPORTED_COMPLEXITIES",
    "RouterAgent",
]
