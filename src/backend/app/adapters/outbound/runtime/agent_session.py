"""Concrete in-process control channel passed to agents."""

from __future__ import annotations

import asyncio
from typing import cast

from app.domain.errors import AgentNotRunningError

_CLOSED = object()


class AsyncQueueAgentSession:
    """Queue-backed :class:`AgentSession` used by the asyncio executor."""

    def __init__(self, run_id: str) -> None:
        self._run_id = run_id
        self._queue: asyncio.Queue[object] = asyncio.Queue()
        self._closed = False

    @property
    def is_closed(self) -> bool:
        return self._closed

    async def receive_instruction(self) -> str | None:
        if self._closed and self._queue.empty():
            return None
        item = await self._queue.get()
        if item is _CLOSED:
            return None
        return cast(str, item)

    def drain_instructions(self) -> list[str]:
        instructions: list[str] = []
        while True:
            try:
                item = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item is _CLOSED:
                continue
            instructions.append(cast(str, item))
        return instructions

    def send_instruction(self, instruction: str) -> None:
        if self._closed:
            raise AgentNotRunningError(self._run_id, "closed")
        self._queue.put_nowait(instruction)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._queue.put_nowait(_CLOSED)
