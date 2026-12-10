"""Adapters that normalize discovered agent objects.

Two contracts are supported:

* Generic agents expose ``run(parameters)`` or ``run(parameters, session)``
  with optional ``redirect(instruction)`` and ``stop()`` hooks.
* LangGraph agents expose ``ainvoke``/``invoke`` (notably every subclass of
  ``src.agents.base.BaseAgent``). Redirects are queued and executed as
  follow-up turns on the same conversation thread after the current turn.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Callable, Mapping
from typing import Any

from app.adapters.outbound.agents.serialization import to_jsonable
from app.application.ports.agent_handle import AgentHandle
from app.application.ports.agent_session import AgentSession
from app.domain.errors import AgentExecutionError, AgentLoadError

logger = logging.getLogger(__name__)


def wrap_agent(agent: Any, *, agent_name: str, source: str) -> AgentHandle:
    """Wrap a raw agent object in the interface used by the runtime."""
    if agent is None:
        raise AgentLoadError(agent_name, f"{source} produced no agent instance.")

    if callable(getattr(agent, "run", None)):
        return CallableAgentHandle(agent, agent_name=agent_name)

    if callable(getattr(agent, "ainvoke", None)):
        return LangGraphAgentHandle(agent, agent_name=agent_name, prefer_async=True)

    if callable(getattr(agent, "invoke", None)):
        return LangGraphAgentHandle(agent, agent_name=agent_name, prefer_async=False)

    raise AgentLoadError(
        agent_name,
        f"{source} must expose run(parameters), ainvoke(...) or invoke(...).",
    )


class CallableAgentHandle(AgentHandle):
    """Adapter for the lightweight ``run`` agent contract."""

    def __init__(self, agent: Any, *, agent_name: str) -> None:
        self._agent = agent
        self._agent_name = agent_name
        self._run = agent.run
        self._accepts_session = _accepts_session(self._run)
        self._redirect_hook = getattr(agent, "redirect", None)
        self._stop_hook = getattr(agent, "stop", None)

    @property
    def supports_redirect(self) -> bool:
        return self._accepts_session or callable(self._redirect_hook)

    async def run(self, parameters: Mapping[str, Any], session: AgentSession) -> Any:
        if inspect.iscoroutinefunction(self._run):
            result = _call_run(self._run, parameters, session)
        else:
            result = await asyncio.to_thread(_call_run, self._run, parameters, session)
        if inspect.isawaitable(result):
            result = await result
        return to_jsonable(result)

    async def redirect(self, instruction: str, session: AgentSession) -> None:
        if self._accepts_session:
            session.send_instruction(instruction)
            return
        if callable(self._redirect_hook):
            result = self._redirect_hook(instruction)
            if inspect.isawaitable(result):
                await result
            return
        raise AgentExecutionError(
            f"Agent '{self._agent_name}' does not support redirects."
        )

    async def stop(self) -> None:
        if callable(self._stop_hook):
            result = self._stop_hook()
            if inspect.isawaitable(result):
                await result


class LangGraphAgentHandle(AgentHandle):
    """Adapter for LangGraph-backed agents (including ``BaseAgent``)."""

    def __init__(self, agent: Any, *, agent_name: str, prefer_async: bool) -> None:
        self._agent = agent
        self._agent_name = agent_name
        self._prefer_async = prefer_async

    @property
    def supports_redirect(self) -> bool:
        # Instructions are queued and run as follow-up turns on the same thread
        # once the current graph invocation finishes.
        return True

    async def run(self, parameters: Mapping[str, Any], session: AgentSession) -> Any:
        input_value, invoke_kwargs = self._prepare_input(parameters)
        result = await self._invoke(input_value, invoke_kwargs)

        # Drain instructions queued while the current graph invocation was
        # running. Each redirect becomes a follow-up turn on the same thread.
        while True:
            instructions = session.drain_instructions()
            if not instructions:
                break
            for instruction in instructions:
                result = await self._invoke(instruction, invoke_kwargs)

        return self._normalize_result(result)

    async def redirect(self, instruction: str, session: AgentSession) -> None:
        session.send_instruction(instruction)

    async def stop(self) -> None:
        return None

    async def _invoke(self, input_value: Any, invoke_kwargs: dict[str, Any]) -> Any:
        if self._prefer_async:
            result = self._agent.ainvoke(input_value, **invoke_kwargs)
        else:
            result = await asyncio.to_thread(
                self._agent.invoke, input_value, **invoke_kwargs
            )
        if inspect.isawaitable(result):
            result = await result
        return result

    def _prepare_input(
        self, parameters: Mapping[str, Any]
    ) -> tuple[Any, dict[str, Any]]:
        params = dict(parameters)
        thread_id = params.pop("thread_id", None)
        config = params.pop("config", None)
        context = params.pop("context", None)

        input_keys = [key for key in ("input", "message", "prompt") if key in params]
        if len(input_keys) > 1:
            raise AgentExecutionError(
                f"Agent '{self._agent_name}' accepts only one of "
                "'input', 'message' or 'prompt'."
            )

        if input_keys:
            input_value = params.pop(input_keys[0])
            if params:
                unknown = ", ".join(sorted(params))
                raise AgentExecutionError(
                    f"Unsupported parameter(s) for agent '{self._agent_name}': "
                    f"{unknown}. Use input/message/prompt plus optional "
                    "thread_id, config and context."
                )
        elif params:
            # No explicit message: treat the parameters as a graph state dict.
            input_value = params
        else:
            raise AgentExecutionError(
                f"Agent '{self._agent_name}' requires a 'message', 'input' or "
                "'prompt' parameter."
            )

        if thread_id is not None and not isinstance(thread_id, str):
            raise AgentExecutionError(
                f"Parameter 'thread_id' for agent '{self._agent_name}' must be a string."
            )
        if config is not None and not isinstance(config, Mapping):
            raise AgentExecutionError(
                f"Parameter 'config' for agent '{self._agent_name}' must be an object."
            )

        invoke_kwargs: dict[str, Any] = {}
        if thread_id is not None:
            invoke_kwargs["thread_id"] = thread_id
        if config is not None:
            invoke_kwargs["config"] = dict(config)
        if context is not None:
            invoke_kwargs["context"] = context
        return input_value, invoke_kwargs

    def _normalize_result(self, result: Any) -> Any:
        normalized = to_jsonable(result)
        if isinstance(normalized, dict):
            extract_text = getattr(self._agent, "extract_text", None)
            if callable(extract_text):
                try:
                    text = extract_text(result)
                except Exception:
                    logger.debug(
                        "Could not extract text for agent '%s'",
                        self._agent_name,
                        exc_info=True,
                    )
                else:
                    if isinstance(text, str) and text:
                        normalized.setdefault("text", text)
        return normalized


def _accepts_session(method: Callable[..., Any]) -> bool:
    try:
        signature = inspect.signature(method)
    except (TypeError, ValueError):
        return False
    params = list(signature.parameters.values())
    positional = [
        param
        for param in params
        if param.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    if any(param.name == "session" for param in params):
        return True
    return len(positional) >= 2 or any(
        param.kind is inspect.Parameter.VAR_POSITIONAL for param in params
    )


def _call_run(
    method: Callable[..., Any],
    parameters: Mapping[str, Any],
    session: AgentSession,
) -> Any:
    """Invoke a generic run method while respecting its declared signature."""
    try:
        signature = inspect.signature(method)
    except (TypeError, ValueError):
        return method(dict(parameters))

    params = list(signature.parameters.values())
    positional = [
        param
        for param in params
        if param.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    has_varargs = any(
        param.kind is inspect.Parameter.VAR_POSITIONAL for param in params
    )
    session_param = next((param for param in params if param.name == "session"), None)
    parameters_param = next(
        (param for param in params if param.name in ("parameters", "params")),
        None,
    )

    if (
        session_param is not None
        and session_param.kind is inspect.Parameter.KEYWORD_ONLY
    ):
        if (
            parameters_param is not None
            and parameters_param.kind is inspect.Parameter.KEYWORD_ONLY
            and not positional
            and not has_varargs
        ):
            return method(
                **{
                    parameters_param.name: dict(parameters),
                    "session": session,
                }
            )
        if positional or has_varargs:
            return method(dict(parameters), session=session)
        return method(session=session)

    if (
        parameters_param is not None
        and parameters_param.kind is inspect.Parameter.KEYWORD_ONLY
    ):
        kwargs: dict[str, Any] = {parameters_param.name: dict(parameters)}
        if session_param is not None:
            kwargs["session"] = session
        return method(**kwargs)

    if session_param is not None:
        if len(positional) >= 2 or has_varargs:
            return method(dict(parameters), session)
        if len(positional) == 1:
            if parameters_param is session_param:
                return method(session)
            return method(dict(parameters))

    if not positional and not has_varargs:
        return method()
    if len(positional) == 1:
        return method(dict(parameters))
    return method(dict(parameters), session)
