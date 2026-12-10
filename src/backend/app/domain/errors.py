"""Expected failures raised by the domain and application layers."""

from __future__ import annotations


class DomainError(Exception):
    """Base class for failures that map to an HTTP client error."""


class AgentNotFoundError(DomainError):
    """The requested agent does not exist in the agents folder."""

    def __init__(self, name: str) -> None:
        super().__init__(f"Agent '{name}' was not found in the agents folder.")
        self.name = name


class AgentRunNotFoundError(DomainError):
    """No run exists for the supplied id."""

    def __init__(self, run_id: str) -> None:
        super().__init__(f"Agent run '{run_id}' was not found.")
        self.run_id = run_id


class AgentNotRunningError(DomainError):
    """An operation requires a run that is still running."""

    def __init__(self, run_id: str, status: str) -> None:
        super().__init__(
            f"Agent run '{run_id}' is not running (current status: {status})."
        )
        self.run_id = run_id
        self.status = status


class AgentRedirectNotSupportedError(DomainError):
    """The agent does not expose a way to receive new instructions."""

    def __init__(self, run_id: str) -> None:
        super().__init__(
            f"Agent run '{run_id}' does not support redirects. Implement "
            "run(parameters, session) or a redirect(instruction) method, or use "
            "a LangGraph BaseAgent subclass."
        )
        self.run_id = run_id


class AgentLoadError(DomainError):
    """The agent module exists but could not be turned into a usable agent."""

    def __init__(self, name: str, reason: str) -> None:
        super().__init__(f"Agent '{name}' could not be loaded: {reason}")
        self.name = name
        self.reason = reason


class AgentExecutionError(DomainError):
    """An agent could not be started or controlled."""
