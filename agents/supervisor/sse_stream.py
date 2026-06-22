"""Server-Sent-Events plumbing for streaming Executor progress to clients.

The supervisor's REST surface adds:

    GET /stream/task/{task_id}?accountId=...&userId=...

which returns a `text/event-stream` response. Each Executor step
transition is encoded as one SSE frame:

    event: step.transition
    data: {"task_id":"...","step_id":"...","status":"running",...}

We intentionally keep this module FastAPI-free at the type level so it
can be unit-tested without spinning up a server. Driver wires the
StreamingResponse separately.
"""

from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

from progress_bus import ProgressBus, ProgressEvent

HEARTBEAT_SECONDS = 15.0
"""Send a `:keepalive` comment if no real event arrives in this window.

Some intermediaries (nginx, ALB) drop idle SSE connections; sending a
comment line keeps the socket warm without polluting the event stream
the client sees.
"""


def encode_sse_frame(event: ProgressEvent) -> str:
    """Encode a ProgressEvent as a single SSE frame string.

    Each SSE frame is two lines (`event:` + `data:`) followed by a blank
    line. The `data:` payload is JSON so clients can `JSON.parse` it
    directly in the browser.
    """
    body = json.dumps(event.to_jsonable(), ensure_ascii=False)
    return f"event: {event.event_type}\ndata: {body}\n\n"


async def stream_events(
    *,
    bus: ProgressBus,
    account_id: str,
    task_id: str,
    heartbeat_seconds: float = HEARTBEAT_SECONDS,
    stop_on_task_complete: bool = True,
) -> AsyncIterator[str]:
    """Async generator yielding SSE frames for one (account_id, task_id).

    The caller is expected to wrap it in a `StreamingResponse(..., media_type="text/event-stream")`.

    Heartbeat behaviour: if the bus is silent for `heartbeat_seconds`,
    we emit a single `:keepalive` comment line (not parsed by the
    EventSource API) so the underlying TCP socket stays open. This is
    important because many enterprise load balancers idle-close at 30s.
    """
    subscription = await bus.subscribe(account_id=account_id, task_id=task_id)
    try:
        while True:
            try:
                event = await subscription.get(timeout=heartbeat_seconds)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
                continue
            yield encode_sse_frame(event)
            if stop_on_task_complete and event.event_type == "task.completed":
                # Task-level terminal event arrived; close the stream so the
                # client doesn't hang forever (it can re-subscribe if it
                # missed events via a separate replay endpoint).
                return
    finally:
        await subscription.aclose()


__all__ = ["HEARTBEAT_SECONDS", "encode_sse_frame", "stream_events"]
