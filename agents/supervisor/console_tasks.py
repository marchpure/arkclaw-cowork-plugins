"""Mockup task lifecycle for the test console.

The real `driver/driver.py` exposes a full `/submit → /run_task →
/tasks/{id}/status` pipeline backed by the orchestrator/planner. The test
console is a single-process demo that doesn't have that pipeline wired
end-to-end yet (no AppCenter, no real planner state machine), but the SPA
still needs to drive the user-facing flow so the eventual swap to a real
backend is one-line.

This module ships an in-memory `MockTaskStore` + an asyncio "simulator"
that advances a task through `awaiting_confirmation → planning → running
→ completed` with timed events. The task's final answer comes from the
existing `ChatOrchestrator` so high-risk vs. allowed routing still
behaves correctly; only the staged progression is fake.

When the actual task system arrives, swap `MockTaskStore` for whatever
adapter talks to it and `simulate_task` for the real polling loop —
the API surface stays the same.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


TASK_TERMINAL = {"completed", "failed", "canceled"}


@dataclass
class TaskEvent:
    ts: str
    status: str
    message: str
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class MockTask:
    task_id: str
    account_id: str
    user_id: str
    session_id: str
    thread_id: str
    prompt: str
    intent_type: str
    grounding_status: str
    capability_type: str
    capability_name: str
    notes: list[str]
    # awaiting_confirmation | planning | running | completed | failed | canceled
    status: str = "submitted"
    answer: str = ""
    citations: list[dict[str, Any]] = field(default_factory=list)
    events: list[TaskEvent] = field(default_factory=list)
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    # When non-None, the SSE stream route performs the LLM call live
    # instead of chunking a cached `answer`. Carries
    # `{kind: "direct", messages: [...], model: "..."}` set by
    # `ChatOrchestrator._compose_answer` for direct_answer + LLM-key
    # paths. Never serialised over the wire — `to_dict` strips it so
    # the SPA's `/api/tasks/{tid}/status` payload stays sanitised
    # (the messages array could include sensitive history).
    deferred_llm: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["events"] = [asdict(e) for e in self.events]
        d["is_terminal"] = self.status in TASK_TERMINAL
        # Strip server-only field — see `deferred_llm` docstring.
        d.pop("deferred_llm", None)
        return d


class TaskNotFound(LookupError):
    pass


class TaskAccessDenied(PermissionError):
    pass


class MockTaskStore:
    """Process-local task store. NOT persisted — restarting the console
    drops in-flight tasks. That's fine for a mockup; the chat_messages
    SQLite store still keeps the final answer once the task completes
    and the SPA persists it to the active thread.
    """

    def __init__(self) -> None:
        self._tasks: dict[str, MockTask] = {}
        self._lock = threading.Lock()

    def create(self, **kwargs: Any) -> MockTask:
        task = MockTask(task_id=f"task-{uuid.uuid4().hex[:16]}", **kwargs)
        with self._lock:
            self._tasks[task.task_id] = task
        self._append_event(task.task_id, "submitted", "task submitted")
        return task

    def get(self, *, account_id: str, user_id: str, task_id: str) -> MockTask:
        with self._lock:
            task = self._tasks.get(task_id)
        if task is None:
            raise TaskNotFound(f"task {task_id} not found")
        if task.account_id != account_id or task.user_id != user_id:
            raise TaskAccessDenied("task not accessible to this identity")
        return task

    def list_for(self, *, account_id: str, user_id: str, limit: int = 50) -> list[MockTask]:
        with self._lock:
            results = [t for t in self._tasks.values() if t.account_id == account_id and t.user_id == user_id]
        results.sort(key=lambda t: t.created_at, reverse=True)
        return results[:limit]

    def update_status(
        self, task_id: str, status: str, message: str = "", payload: dict[str, Any] | None = None
    ) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            task.status = status
            task.updated_at = _now()
            task.events.append(
                TaskEvent(
                    ts=task.updated_at,
                    status=status,
                    message=message or status,
                    payload=dict(payload or {}),
                )
            )

    def _append_event(self, task_id: str, status: str, message: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            task.events.append(TaskEvent(ts=_now(), status=status, message=message))
            task.updated_at = _now()

    def finish(
        self,
        task_id: str,
        *,
        answer: str | None = None,
        citations: list[dict[str, Any]] | None = None,
        status: str = "completed",
    ) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            # Preserve the answer/citations baked in at task creation time
            # when the caller doesn't pass them — the simulator finishes
            # with `finish(task_id, status="completed")` and would otherwise
            # clobber the eager orchestrator answer, so the SPA renders
            # "(no answer)".
            if answer is not None:
                task.answer = answer
            if citations is not None:
                task.citations = list(citations)
            task.status = status
            task.updated_at = _now()
            task.events.append(
                TaskEvent(
                    ts=task.updated_at,
                    status=status,
                    message=f"task {status}",
                )
            )


_STORE: MockTaskStore | None = None


def get_task_store() -> MockTaskStore:
    global _STORE
    if _STORE is None:
        _STORE = MockTaskStore()
    return _STORE


def reset_task_store() -> None:
    """Test helper."""
    global _STORE
    _STORE = None


# ---------------------------------------------------------------------------
# Mode classification — mirrors the conceptual driver /submit decision
# ---------------------------------------------------------------------------

# Capability types that the driver's real pipeline would background-execute
# rather than answer synchronously. Anything matching here goes "task" mode.
_ASYNC_CAPABILITY_TYPES = {
    "mcp",
    "skills_sandbox",
    "file_qa",
    "multimodal",
    "ai_search",
    "enterprise_knowledge",
    "personal_task",
}


def decide_mode(
    *,
    grounding_status: str,
    intent_type: str,
    capability_type: str,
) -> str:
    """Pick one of: confirm | clarify | unsupported | task | sync.

    Order matters: grounding wins, then intent steers between "task"
    (background) and "sync" (LLM chat).
    """
    status = (grounding_status or "").lower()
    if status == "need_confirmation":
        return "confirm"
    if status == "clarify":
        return "clarify"
    if status == "unsupported":
        return "unsupported"
    if (capability_type or "") in _ASYNC_CAPABILITY_TYPES:
        return "task"
    if (intent_type or "") == "plan":
        return "task"
    return "sync"


# ---------------------------------------------------------------------------
# Simulator — async coroutine that advances a task through fake stages
# ---------------------------------------------------------------------------


def simulate_task(
    task_id: str,
    *,
    store: MockTaskStore,
    delays: tuple[float, float, float] = (0.4, 1.0, 1.6),
) -> threading.Thread:
    """Drive a task through planning → running → completed in a daemon thread.

    Threading (not asyncio.create_task) so the simulator survives across
    ASGI request boundaries — the TestClient cancels background asyncio
    tasks when its per-request loop closes, which manifested as every
    submitted task reaching `canceled` instantly. The simulator does no
    real work: the answer is set at task creation time and we just toggle
    status to make the lifecycle visible to the SPA.

    Returns the thread so callers (tests) can join if they need to.
    """

    def _runner() -> None:
        try:
            time.sleep(delays[0])
            if _is_canceled(store, task_id):
                return
            store.update_status(task_id, "planning", "router → planner → 拆分子任务")
            time.sleep(delays[1])
            if _is_canceled(store, task_id):
                return
            store.update_status(task_id, "running", "executor 调度能力 / 等待回执")
            time.sleep(delays[2])
            if _is_canceled(store, task_id):
                return
            store.finish(task_id, status="completed")
        except Exception as exc:  # pragma: no cover — defensive
            store.finish(task_id, status="failed", answer=f"simulator error: {exc}")

    thread = threading.Thread(target=_runner, daemon=True, name=f"mocktask-{task_id[:10]}")
    thread.start()
    return thread


def _is_canceled(store: MockTaskStore, task_id: str) -> bool:
    with store._lock:  # type: ignore[reportPrivateUsage]
        task = store._tasks.get(task_id)
        return task is not None and task.status == "canceled"


__all__ = [
    "MockTask",
    "MockTaskStore",
    "TaskEvent",
    "TaskNotFound",
    "TaskAccessDenied",
    "TASK_TERMINAL",
    "decide_mode",
    "get_task_store",
    "reset_task_store",
    "simulate_task",
]
