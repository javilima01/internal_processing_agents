"""Asyncio task-based implementation of the agent executor port."""

from __future__ import annotations

import asyncio
import inspect
import logging
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from app.adapters.outbound.runtime.agent_session import AsyncQueueAgentSession
from app.application.ports.agent_catalog import ResolvedAgent
from app.application.ports.agent_executor import AgentExecutorPort
from app.application.ports.agent_handle import AgentHandle
from app.application.ports.agent_run_repository import AgentRunRepositoryPort
from app.domain.errors import (
    AgentExecutionError,
    AgentNotRunningError,
    AgentRedirectNotSupportedError,
    DomainError,
)
from app.domain.models import AgentRun

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _Execution:
    run: AgentRun
    handle: AgentHandle
    session: AsyncQueueAgentSession
    task: asyncio.Task[None]


class AsyncioAgentExecutor(AgentExecutorPort):
    """Runs each agent invocation in its own asyncio task.

    State is kept in the injected repository. A production deployment can swap
    the in-memory repository for a database and, if it runs multiple workers,
    move task ownership to a dedicated worker process.
    """

    def __init__(self, runs: AgentRunRepositoryPort) -> None:
        self._runs = runs
        self._executions: dict[str, _Execution] = {}

    async def start(self, run: AgentRun, agent: ResolvedAgent) -> None:
        try:
            created = agent.factory()
            handle = await created if inspect.isawaitable(created) else created
        except DomainError as exc:
            run.mark_failed(str(exc))
            await self._runs.save(run)
            raise
        except Exception as exc:  # pragma: no cover - defensive path
            message = (
                f"Could not create agent '{agent.name}': {type(exc).__name__}: {exc}"
            )
            run.mark_failed(message)
            await self._runs.save(run)
            raise AgentExecutionError(message) from exc

        if not callable(getattr(handle, "run", None)):
            message = f"Agent '{agent.name}' produced an object without a run method."
            run.mark_failed(message)
            await self._runs.save(run)
            raise AgentExecutionError(message)

        session = AsyncQueueAgentSession(run.id)
        run.mark_running()
        await self._runs.save(run)

        task = asyncio.create_task(
            self._execute(run, handle, session),
            name=f"agent-run:{run.id}",
        )
        execution = _Execution(
            run=run,
            handle=handle,
            session=session,
            task=task,
        )
        self._executions[run.id] = execution
        task.add_done_callback(
            lambda _task, run_id=run.id: self._executions.pop(run_id, None)
        )
        logger.info("Started agent run %s for agent '%s'", run.id, run.agent_name)

    async def _execute(
        self,
        run: AgentRun,
        handle: AgentHandle,
        session: AsyncQueueAgentSession,
    ) -> None:
        try:
            result: Any = await handle.run(run.parameters, session)
            run.mark_completed(result)
            logger.info("Agent run %s completed", run.id)
        except asyncio.CancelledError:
            run.mark_stopped()
            logger.info("Agent run %s stopped", run.id)
            raise
        except DomainError as exc:
            run.mark_failed(str(exc))
            logger.warning("Agent run %s failed: %s", run.id, exc)
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            run.mark_failed(message)
            logger.exception("Agent run %s failed", run.id)
        finally:
            session.close()
            try:
                await self._runs.save(run)
            except Exception:  # pragma: no cover - defensive path
                logger.exception("Could not persist state of agent run %s", run.id)

    async def stop(self, run: AgentRun) -> None:
        execution = self._executions.get(run.id)
        if execution is None:
            if run.is_running:
                run.mark_stopped()
                await self._runs.save(run)
            return

        run.mark_stopped()
        await self._runs.save(run)
        execution.session.close()

        try:
            await execution.handle.stop()
        except Exception:
            logger.warning(
                "Cleanup hook for agent run %s failed", run.id, exc_info=True
            )

        execution.task.cancel()
        with suppress(asyncio.CancelledError):
            await execution.task
        self._executions.pop(run.id, None)
        logger.info("Stopped agent run %s", run.id)

    async def redirect(self, run: AgentRun, instruction: str) -> None:
        execution = self._executions.get(run.id)
        if execution is None or not run.is_running:
            raise AgentNotRunningError(run.id, run.status.value)
        if not execution.handle.supports_redirect:
            raise AgentRedirectNotSupportedError(run.id)

        try:
            await execution.handle.redirect(instruction, execution.session)
        except DomainError:
            raise
        except Exception as exc:
            raise AgentExecutionError(
                f"Agent '{run.agent_name}' failed to accept the redirect: {exc}"
            ) from exc

        run.add_redirect(instruction)
        await self._runs.save(run)
        logger.info("Redirected agent run %s", run.id)

    async def shutdown(self) -> None:
        executions = list(self._executions.values())
        for execution in executions:
            try:
                await self.stop(execution.run)
            except Exception:  # pragma: no cover - best effort during shutdown
                logger.exception(
                    "Could not stop agent run %s during shutdown", execution.run.id
                )
        self._executions.clear()
