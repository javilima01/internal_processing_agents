"""Shared base class for the project's LangGraph-backed agents.

Subclasses stay declarative: they declare their name, description, prompt,
model and tools, while :class:`BaseAgent` owns the boilerplate for building
and running the underlying LangGraph graph.

Example:
    from langchain.tools import tool

    from src.agents.base import BaseAgent


    @tool
    def lookup_employee(employee_id: str) -> str:
        \"\"\"Look up an employee by their id.\"\"\"
        ...


    class HRAgent(BaseAgent):
        name = "hr"
        description = "Answers HR policy and employee questions."
        system_prompt = "You are the HR assistant for Acme. Be concise and accurate."
        model = "openai:gpt-5.5"  # or any model supported by init_chat_model
        tools = [lookup_employee]


    agent = HRAgent()
    print(agent.chat("How many vacation days do I have?"))

The compiled graph is cached and built lazily on the first call. Use
:meth:`BaseAgent.rebuild` after changing agent configuration at runtime.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from typing import Any, TypeAlias, cast
from uuid import uuid4

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.cache.base import BaseCache
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore
from langgraph.types import Command, StreamMode

# Load a project-root .env without overriding exported variables.
load_dotenv()

ToolLike: TypeAlias = BaseTool | Callable[..., Any] | dict[str, Any]
"""Anything ``create_agent`` accepts as a tool."""

AgentInput: TypeAlias = (
    str | BaseMessage | Sequence[BaseMessage] | dict[str, Any] | Command | None
)
"""Accepted inputs for the public run methods."""

AgentResult: TypeAlias = dict[str, Any]
"""State returned by the underlying LangGraph graph."""


class BaseAgent:
    """Base class for the project's LangGraph agents.

    Subclasses can override any of the class attributes below. The constructor
    accepts the same values as keyword arguments, so an agent can also be
    configured per instance (useful for tests or per-tenant models).

    Attributes:
        name: Stable identifier used by supervisors/routers. Defaults to the
            subclass name.
        description: Human-readable description of the agent's purpose. Used
            by routing/orchestration code.
        system_prompt: System prompt passed to the model.
        model: A LangChain model instance or a ``"provider:model"`` string.
            When omitted, the ``AGENT_MODEL`` environment variable is used.
        model_env_var: Environment variable used as the model fallback.
        api_key: Optional API key. Falls back to ``AGENT_API_KEY``.
        base_url: Optional provider base URL. Falls back to ``AGENT_BASE_URL``.
        temperature: Optional sampling temperature. Falls back to
            ``AGENT_TEMPERATURE``.
        max_tokens: Optional output-token limit. Falls back to
            ``AGENT_MAX_TOKENS``.
        timeout: Optional request timeout in seconds. Falls back to
            ``AGENT_TIMEOUT``.
        max_retries: Optional retry count. Falls back to ``AGENT_MAX_RETRIES``.
        model_options: Extra keyword arguments passed to ``init_chat_model``.
            These take precedence over the values above.
        tools: Tools exposed to the model.
        middleware: LangChain agent middleware.
        response_format: Optional Pydantic model/dict used for structured output.
        state_schema: Optional agent state schema (extends ``AgentState``).
        context_schema: Optional schema for per-run context.
        checkpointer: Checkpointer used for conversation persistence. When not
            provided and ``use_memory=True``, an ``InMemorySaver`` is created
            for this instance.
        store: Optional long-term memory store.
        interrupt_before: Graph nodes to interrupt before.
        interrupt_after: Graph nodes to interrupt after.
        debug: Enable LangGraph debug output.
        cache: Optional graph cache.
        build_kwargs: Extra keyword arguments forwarded to ``create_agent``.
            These take precedence over the values above.

    A project-root ``.env`` file is loaded automatically. If the generic
    ``AGENT_*`` variables are not set, provider integrations still fall back to
    their standard variables (for example ``OPENAI_API_KEY`` and
    ``OPENAI_BASE_URL``).

    Example:
        A minimal subclass only needs a prompt, model and (optionally) tools::

            class ProcurementAgent(BaseAgent):
                name = "procurement"
                description = "Handles purchase orders and supplier questions."
                system_prompt = "You are the procurement assistant..."
                model = "openai:gpt-5.5"
                tools = [create_purchase_order, list_suppliers]
    """

    name: str = ""
    description: str = ""
    system_prompt: str | SystemMessage | None = None
    model: str | BaseChatModel | None = None
    model_env_var: str = "AGENT_MODEL"
    api_key: str | None = None
    base_url: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    timeout: float | None = None
    max_retries: int | None = None
    model_options: Mapping[str, Any] | None = None
    api_key_env_var: str = "AGENT_API_KEY"
    base_url_env_var: str = "AGENT_BASE_URL"
    temperature_env_var: str = "AGENT_TEMPERATURE"
    max_tokens_env_var: str = "AGENT_MAX_TOKENS"
    timeout_env_var: str = "AGENT_TIMEOUT"
    max_retries_env_var: str = "AGENT_MAX_RETRIES"
    tools: Sequence[ToolLike] = ()
    middleware: Sequence[AgentMiddleware] = ()
    response_format: Any = None
    state_schema: type[Any] | None = None
    context_schema: type[Any] | None = None
    checkpointer: BaseCheckpointSaver | None = None
    store: BaseStore | None = None
    interrupt_before: Sequence[str] | None = None
    interrupt_after: Sequence[str] | None = None
    debug: bool = False
    cache: BaseCache | None = None
    build_kwargs: Mapping[str, Any] | None = None

    def __init__(
        self,
        *,
        name: str | None = None,
        description: str | None = None,
        system_prompt: str | SystemMessage | None = None,
        model: str | BaseChatModel | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        model_options: Mapping[str, Any] | None = None,
        tools: Sequence[ToolLike] | None = None,
        middleware: Sequence[AgentMiddleware] | None = None,
        response_format: Any = None,
        state_schema: type[Any] | None = None,
        context_schema: type[Any] | None = None,
        checkpointer: BaseCheckpointSaver | None = None,
        store: BaseStore | None = None,
        interrupt_before: Sequence[str] | None = None,
        interrupt_after: Sequence[str] | None = None,
        debug: bool | None = None,
        cache: BaseCache | None = None,
        build_kwargs: Mapping[str, Any] | None = None,
        use_memory: bool = True,
        thread_id: str | None = None,
    ) -> None:
        """Create an agent.

        Keyword arguments override the matching class attribute when they are
        not ``None``.

        Args:
            use_memory: Create an ``InMemorySaver`` checkpointer when no
                checkpointer was supplied. Disable for stateless agents.
            thread_id: Conversation thread used when a call does not provide
                one. A random id is generated when omitted.
        """
        cls = type(self)
        self.name = name or cls.name or cls.__name__
        self.description = cls.description if description is None else description
        self.system_prompt = (
            cls.system_prompt if system_prompt is None else system_prompt
        )
        self.model = cls.model if model is None else model
        self.api_key = cls.api_key if api_key is None else api_key
        self.base_url = cls.base_url if base_url is None else base_url
        self.temperature = cls.temperature if temperature is None else temperature
        self.max_tokens = cls.max_tokens if max_tokens is None else max_tokens
        self.timeout = cls.timeout if timeout is None else timeout
        self.max_retries = cls.max_retries if max_retries is None else max_retries
        self.model_options = {**(cls.model_options or {}), **(model_options or {})}
        self.tools = list(cls.tools if tools is None else tools)
        self.middleware = list(cls.middleware if middleware is None else middleware)
        self.response_format = (
            cls.response_format if response_format is None else response_format
        )
        self.state_schema = cls.state_schema if state_schema is None else state_schema
        self.context_schema = (
            cls.context_schema if context_schema is None else context_schema
        )
        self.store = cls.store if store is None else store
        self.interrupt_before = (
            cls.interrupt_before if interrupt_before is None else interrupt_before
        )
        self.interrupt_after = (
            cls.interrupt_after if interrupt_after is None else interrupt_after
        )
        self.debug = cls.debug if debug is None else debug
        self.cache = cls.cache if cache is None else cache
        self.build_kwargs = {**(cls.build_kwargs or {}), **(build_kwargs or {})}

        if checkpointer is not None:
            self.checkpointer = checkpointer
        elif cls.checkpointer is not None:
            self.checkpointer = cls.checkpointer
        elif use_memory:
            self.checkpointer = InMemorySaver()
        else:
            self.checkpointer = None

        self.thread_id = thread_id or str(uuid4())
        self._graph: CompiledStateGraph | None = None

    # ------------------------------------------------------------------
    # Declarative hooks (override for dynamic behavior)
    # ------------------------------------------------------------------
    def get_model(self) -> str | BaseChatModel | None:
        """Return the model used to build the agent.

        Model instances are returned untouched. Model strings are resolved via
        ``init_chat_model`` using values from the constructor or environment.
        """
        if isinstance(self.model, BaseChatModel):
            return self.model

        model = self.model or self._getenv_str(self.model_env_var)
        if not model:
            return None
        return init_chat_model(model, **self.get_model_options())

    def get_model_options(self) -> dict[str, Any]:
        """Return model kwargs read from instance config and environment.

        Empty environment values are ignored. Provider-native variables such
        as ``OPENAI_API_KEY`` and ``OPENAI_BASE_URL`` remain available as
        fallbacks inside the provider package when no generic value is set.
        """
        options: dict[str, Any] = {
            "api_key": self.api_key or self._getenv_str(self.api_key_env_var),
            "base_url": self.base_url or self._getenv_str(self.base_url_env_var),
            "temperature": (
                self.temperature
                if self.temperature is not None
                else self._getenv_float(self.temperature_env_var)
            ),
            "max_tokens": (
                self.max_tokens
                if self.max_tokens is not None
                else self._getenv_int(self.max_tokens_env_var)
            ),
            "timeout": (
                self.timeout
                if self.timeout is not None
                else self._getenv_float(self.timeout_env_var)
            ),
            "max_retries": (
                self.max_retries
                if self.max_retries is not None
                else self._getenv_int(self.max_retries_env_var)
            ),
        }
        options = {key: value for key, value in options.items() if value is not None}
        options.update(self.model_options)
        return options

    @staticmethod
    def _getenv_str(name: str) -> str | None:
        """Return a stripped environment value, or ``None`` when empty."""
        value = os.getenv(name)
        return value.strip() if value and value.strip() else None

    @staticmethod
    def _getenv_float(name: str) -> float | None:
        """Read a float environment variable with a clear error message."""
        value = BaseAgent._getenv_str(name)
        if value is None:
            return None
        try:
            return float(value)
        except ValueError as exc:
            raise ValueError(
                f"Environment variable {name!r} must be a number, got {value!r}."
            ) from exc

    @staticmethod
    def _getenv_int(name: str) -> int | None:
        """Read an integer environment variable with a clear error message."""
        value = BaseAgent._getenv_str(name)
        if value is None:
            return None
        try:
            return int(value)
        except ValueError as exc:
            raise ValueError(
                f"Environment variable {name!r} must be an integer, got {value!r}."
            ) from exc

    def get_tools(self) -> list[ToolLike]:
        """Return the tools exposed to the model."""
        return list(self.tools)

    def get_system_prompt(self) -> str | SystemMessage | None:
        """Return the system prompt passed to the model."""
        return self.system_prompt

    def get_middleware(self) -> list[AgentMiddleware]:
        """Return the middleware applied to the agent."""
        return list(self.middleware)

    # ------------------------------------------------------------------
    # Graph lifecycle
    # ------------------------------------------------------------------
    @property
    def graph(self) -> CompiledStateGraph:
        """The lazily built LangGraph graph."""
        return self.build()

    def build(self, *, force: bool = False) -> CompiledStateGraph:
        """Build (or return the cached) LangGraph graph.

        Args:
            force: Rebuild the graph even when one is already cached.

        Raises:
            ValueError: When no model is configured.
        """
        if self._graph is not None and not force:
            return self._graph

        options: dict[str, Any] = {
            "model": self.get_model(),
            "tools": self.get_tools(),
            "system_prompt": self.get_system_prompt(),
            "middleware": self.get_middleware(),
            "response_format": self.response_format,
            "state_schema": self.state_schema,
            "context_schema": self.context_schema,
            "checkpointer": self.checkpointer,
            "store": self.store,
            "interrupt_before": (
                list(self.interrupt_before) if self.interrupt_before else None
            ),
            "interrupt_after": (
                list(self.interrupt_after) if self.interrupt_after else None
            ),
            "debug": self.debug,
            "name": self.name,
            "cache": self.cache,
        }
        options.update(self.build_kwargs)

        if options["model"] is None:
            raise ValueError(
                f"{type(self).__name__} has no model configured. Set the `model` "
                "class attribute, pass `model=...` to the constructor, or set "
                f"the `{self.model_env_var}` environment variable."
            )

        self._graph = create_agent(**options)
        return self._graph

    def rebuild(self) -> CompiledStateGraph:
        """Discard the cached graph and build a fresh one."""
        self._graph = None
        return self.build()

    # ------------------------------------------------------------------
    # Config / threads
    # ------------------------------------------------------------------
    def build_config(
        self,
        config: RunnableConfig | None = None,
        *,
        thread_id: str | None = None,
        **overrides: Any,
    ) -> RunnableConfig:
        """Merge a LangGraph config with this agent's thread defaults.

        Args:
            config: Optional caller-provided config.
            thread_id: Conversation id. Defaults to this instance's current
                thread.
            **overrides: Extra top-level config values (e.g.
                ``recursion_limit=50``) merged last.
        """
        merged: dict[str, Any] = dict(config or {})
        configurable: dict[str, Any] = dict(merged.get("configurable") or {})
        if thread_id is not None:
            configurable["thread_id"] = thread_id
        else:
            configurable.setdefault("thread_id", self.thread_id)
        merged["configurable"] = configurable
        merged.update(overrides)
        return cast(RunnableConfig, merged)

    def new_thread(self) -> str:
        """Start a new conversation thread and return its id."""
        self.thread_id = str(uuid4())
        return self.thread_id

    # ------------------------------------------------------------------
    # Invocation
    # ------------------------------------------------------------------
    def invoke(
        self,
        input: AgentInput,
        *,
        config: RunnableConfig | None = None,
        thread_id: str | None = None,
        context: Any = None,
        **kwargs: Any,
    ) -> AgentResult:
        """Run the agent to completion and return the final graph state."""
        return self.graph.invoke(
            self._prepare_input(input),
            self.build_config(config, thread_id=thread_id),
            context=context,
            **kwargs,
        )

    async def ainvoke(
        self,
        input: AgentInput,
        *,
        config: RunnableConfig | None = None,
        thread_id: str | None = None,
        context: Any = None,
        **kwargs: Any,
    ) -> AgentResult:
        """Async version of :meth:`invoke`."""
        return await self.graph.ainvoke(
            self._prepare_input(input),
            self.build_config(config, thread_id=thread_id),
            context=context,
            **kwargs,
        )

    def stream(
        self,
        input: AgentInput,
        *,
        config: RunnableConfig | None = None,
        thread_id: str | None = None,
        context: Any = None,
        stream_mode: StreamMode | Sequence[StreamMode] | None = None,
        **kwargs: Any,
    ) -> Iterator[Any]:
        """Stream graph updates for a run."""
        return self.graph.stream(
            self._prepare_input(input),
            self.build_config(config, thread_id=thread_id),
            context=context,
            stream_mode=stream_mode,
            **kwargs,
        )

    def astream(
        self,
        input: AgentInput,
        *,
        config: RunnableConfig | None = None,
        thread_id: str | None = None,
        context: Any = None,
        stream_mode: StreamMode | Sequence[StreamMode] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[Any]:
        """Async version of :meth:`stream`."""
        return self.graph.astream(
            self._prepare_input(input),
            self.build_config(config, thread_id=thread_id),
            context=context,
            stream_mode=stream_mode,
            **kwargs,
        )

    def chat(
        self,
        message: str,
        *,
        config: RunnableConfig | None = None,
        thread_id: str | None = None,
        context: Any = None,
        **kwargs: Any,
    ) -> str:
        """Convenience wrapper that runs the agent and returns the reply text."""
        result = self.invoke(
            message,
            config=config,
            thread_id=thread_id,
            context=context,
            **kwargs,
        )
        return self.extract_text(result)

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------
    def get_state(
        self,
        *,
        config: RunnableConfig | None = None,
        thread_id: str | None = None,
        **kwargs: Any,
    ) -> Any:
        """Return the current state snapshot for the conversation."""
        self._require_checkpointer("get_state")
        return self.graph.get_state(
            self.build_config(config, thread_id=thread_id),
            **kwargs,
        )

    async def aget_state(
        self,
        *,
        config: RunnableConfig | None = None,
        thread_id: str | None = None,
        **kwargs: Any,
    ) -> Any:
        """Async version of :meth:`get_state`."""
        self._require_checkpointer("aget_state")
        return await self.graph.aget_state(
            self.build_config(config, thread_id=thread_id),
            **kwargs,
        )

    def update_state(
        self,
        values: dict[str, Any] | Any,
        *,
        config: RunnableConfig | None = None,
        thread_id: str | None = None,
        as_node: str | None = None,
        **kwargs: Any,
    ) -> RunnableConfig:
        """Update the conversation state, e.g. to feed user edits."""
        self._require_checkpointer("update_state")
        return self.graph.update_state(
            self.build_config(config, thread_id=thread_id),
            values,
            as_node=as_node,
            **kwargs,
        )

    async def aupdate_state(
        self,
        values: dict[str, Any] | Any,
        *,
        config: RunnableConfig | None = None,
        thread_id: str | None = None,
        as_node: str | None = None,
        **kwargs: Any,
    ) -> RunnableConfig:
        """Async version of :meth:`update_state`."""
        self._require_checkpointer("aupdate_state")
        return await self.graph.aupdate_state(
            self.build_config(config, thread_id=thread_id),
            values,
            as_node=as_node,
            **kwargs,
        )

    def get_messages(
        self,
        *,
        config: RunnableConfig | None = None,
        thread_id: str | None = None,
    ) -> list[BaseMessage]:
        """Return the conversation messages from the current state."""
        state = self.get_state(config=config, thread_id=thread_id)
        return list(state.values.get("messages", []))

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _prepare_input(input: AgentInput) -> Any:
        """Normalize user-friendly input into LangGraph state."""
        if input is None or isinstance(input, (dict, Command)):
            return input
        if isinstance(input, str):
            return {"messages": [HumanMessage(content=input)]}
        if isinstance(input, BaseMessage):
            return {"messages": [input]}
        if isinstance(input, Sequence):
            messages = list(input)
            if not all(isinstance(message, BaseMessage) for message in messages):
                raise TypeError(
                    "Sequence input must contain only BaseMessage instances."
                )
            return {"messages": messages}
        raise TypeError(
            "Unsupported agent input. Expected a string, BaseMessage, sequence "
            f"of BaseMessage, state dict, Command, or None; got {type(input)!r}."
        )

    @staticmethod
    def extract_text(result: AgentResult) -> str:
        """Extract the last AI message's text from a graph result."""
        if not isinstance(result, dict):
            return ""
        for message in reversed(result.get("messages") or []):
            if isinstance(message, AIMessage):
                return BaseAgent._content_to_text(message.content)
        return ""

    @staticmethod
    def _content_to_text(content: Any) -> str:
        """Flatten string or content-block message content into text."""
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

    def _require_checkpointer(self, operation: str) -> None:
        """Fail with a useful message when stateful operations are unavailable."""
        if self.checkpointer is None:
            raise RuntimeError(
                f"{type(self).__name__}.{operation}() requires a checkpointer. "
                "Pass `use_memory=True` (the default) or supply a checkpointer."
            )

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(name={self.name!r}, "
            f"model={self.model!r}, tools={len(self.tools)})"
        )


__all__ = ["AgentInput", "AgentResult", "BaseAgent", "ToolLike"]
