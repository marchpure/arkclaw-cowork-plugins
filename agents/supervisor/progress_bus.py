"""Progress bus used by Executor + adapters to stream lifecycle events.

Two responsibilities:
  * `publish(event)` is called by Executor / adapters as soon as a step
    transitions. It is fire-and-forget so it never blocks the hot path.
  * `subscribe(filter)` returns an async iterator a server-sent-events
    endpoint can drain. Each subscriber gets its own bounded `asyncio.Queue`
    so a slow client cannot back-pressure the producer.

Per-tenant isolation: events are routed by `(account_id, task_id)`; a
subscriber can only see events whose `account_id` matches the one it
authenticated with.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, AsyncIterator

_DEFAULT_QUEUE_CAPACITY = 256
# Sent right after subscription so an SSE client can confirm the stream is
# alive before any real work emits.
EVENT_TYPE_READY = "stream.ready"


@dataclass(frozen=True)
class ProgressEvent:
    event_type: str  # e.g. "step.transition", "tool.call", "stream.ready"
    account_id: str
    task_id: str
    step_id: str = ""
    status: str = ""  # "queued" | "running" | "completed" | "failed" | "cancelled" | ...
    capability_type: str = ""
    capability_name: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)
    trace_id: str = ""

    def to_jsonable(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class _Subscription:
    sub_id: str
    account_id: str
    task_id: str
    queue: asyncio.Queue


class ProgressBus:
    """In-memory pub/sub; one instance per supervisor process is enough.

    Subscribers identify themselves by `(account_id, task_id)`. Both are
    required — listening across tasks or across accounts is intentionally
    not supported, because the SSE endpoint must enforce tenant scope.
    """

    def __init__(self, *, queue_capacity: int = _DEFAULT_QUEUE_CAPACITY) -> None:
        self._queue_capacity = queue_capacity
        self._subs: dict[str, _Subscription] = {}
        self._lock = asyncio.Lock()

    async def publish(self, event: ProgressEvent) -> int:
        """Deliver `event` to every matching subscriber.

        Returns the number of subscribers that accepted it. Slow / full
        subscribers are skipped silently to avoid blocking Executor.
        """
        delivered = 0
        for sub in list(self._subs.values()):
            if sub.account_id != event.account_id:
                continue
            if sub.task_id != event.task_id:
                continue
            try:
                sub.queue.put_nowait(event)
                delivered += 1
            except asyncio.QueueFull:
                # Drop this event for this subscriber rather than block
                # Executor; the client can reconnect to resync.
                continue
        return delivered

    async def subscribe(
        self,
        *,
        account_id: str,
        task_id: str,
    ) -> "ProgressSubscription":
        if not account_id or not task_id:
            raise ValueError("account_id and task_id are required for a subscription")
        sub = _Subscription(
            sub_id=uuid.uuid4().hex,
            account_id=account_id,
            task_id=task_id,
            queue=asyncio.Queue(maxsize=self._queue_capacity),
        )
        async with self._lock:
            self._subs[sub.sub_id] = sub
        ready = ProgressEvent(
            event_type=EVENT_TYPE_READY,
            account_id=account_id,
            task_id=task_id,
            payload={"sub_id": sub.sub_id},
        )
        await self.publish(ready)
        return ProgressSubscription(bus=self, sub=sub)

    async def _drop(self, sub_id: str) -> None:
        async with self._lock:
            self._subs.pop(sub_id, None)

    def active_subscriber_count(self) -> int:
        return len(self._subs)


class ProgressSubscription:
    """Async iterator over events for one subscriber."""

    def __init__(self, *, bus: ProgressBus, sub: _Subscription) -> None:
        self._bus = bus
        self._sub = sub
        self._closed = False

    @property
    def account_id(self) -> str:
        return self._sub.account_id

    @property
    def task_id(self) -> str:
        return self._sub.task_id

    async def __aenter__(self) -> "ProgressSubscription":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        await self.aclose()
        return False

    def __aiter__(self) -> AsyncIterator[ProgressEvent]:
        return self._iter()

    async def _iter(self) -> AsyncIterator[ProgressEvent]:
        while not self._closed:
            event: ProgressEvent = await self._sub.queue.get()
            yield event

    async def get(self, timeout: float | None = None) -> ProgressEvent:
        if timeout is None:
            return await self._sub.queue.get()
        return await asyncio.wait_for(self._sub.queue.get(), timeout=timeout)

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._bus._drop(self._sub.sub_id)


_GLOBAL_BUS: ProgressBus | None = None


def get_global_bus() -> ProgressBus:
    """Return a process-wide bus; convenient when injection is impractical."""
    global _GLOBAL_BUS
    if _GLOBAL_BUS is None:
        _GLOBAL_BUS = ProgressBus()
    return _GLOBAL_BUS


def reset_global_bus() -> None:
    """Test helper: drop the global bus so a fresh test starts clean."""
    global _GLOBAL_BUS
    _GLOBAL_BUS = None


__all__ = [
    "EVENT_TYPE_READY",
    "ProgressBus",
    "ProgressEvent",
    "ProgressSubscription",
    "get_global_bus",
    "reset_global_bus",
]
