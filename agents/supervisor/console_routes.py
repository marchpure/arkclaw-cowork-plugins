"""APIRouter that powers the test console.

These routes wrap the existing in-process adapters (FileQA / MCP / Sandbox /
Multimodal) so a browser can drive every capability end-to-end without the
full driver stack (no AppCenter, no ResourceService, no model key). The
router is mounted by both:

  * `test_console_server.py` — standalone dev app, no cloud config needed.
  * `driver/driver.py` — under `/console`, behind `SUPERVISOR_ENABLE_TEST_CONSOLE=true`,
    so the same UI can talk to the real driver.

The adapter logic itself lives in `files/`, `file_qa/`, `mcp_adapter/`,
`sandbox/`, `multimodal/`; this module is just the HTTP surface.
"""

from __future__ import annotations

import functools
import logging
import mimetypes
import os
import time
import uuid
from pathlib import Path
from typing import Any

from capability_registry import AdapterRequest, CapabilityDescriptor, CapabilityType
from console_state import ConsoleState, get_state
from fastapi import APIRouter, Body, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from observability import get_current_trace_id, get_observability, record_adapter_result
from progress_bus import ProgressEvent
from sse_stream import stream_events

logger = logging.getLogger("arkclaw.console")
router = APIRouter()

# Path to the SPA assets bundled alongside this module. The share viewer
# reuses the same index.html (with SHARED_TOKEN injected) so we don't ship
# a second SPA. Both the standalone server and the driver mount this file.
_WEBUI_DIR = Path(__file__).resolve().parent / "webui"


def _asset_version() -> str:
    candidates = [
        _WEBUI_DIR / "app.js",
        _WEBUI_DIR / "styles.css",
        _WEBUI_DIR / "index.html",
        # Standalone share viewer assets — included so the cache-busting
        # version flips when share.* changes too.
        _WEBUI_DIR / "share.html",
        _WEBUI_DIR / "share.css",
        _WEBUI_DIR / "share.js",
    ]
    mtimes = [int(p.stat().st_mtime) for p in candidates if p.exists()]
    return str(max(mtimes)) if mtimes else "0"


def _identity(request: Request) -> tuple[str, str, str]:
    account_id = (
        request.headers.get("X-Acct-Id")
        or request.query_params.get("accountId")
        or os.getenv("CONSOLE_DEFAULT_ACCOUNT", "acct-demo")
    )
    user_id = (
        request.headers.get("X-User-Id")
        or request.query_params.get("userId")
        or os.getenv("CONSOLE_DEFAULT_USER", "alice")
    )
    session_id = request.headers.get("X-Session-Id") or request.query_params.get("sessionId") or "default-session"
    if not account_id or not user_id:
        raise HTTPException(400, detail="account_id and user_id are required")
    return account_id, user_id, session_id


def _require_thread_in_session(
    *,
    account_id: str,
    user_id: str,
    session_id: str,
    thread_id: str,
):
    """Fetch a thread and assert it belongs to `session_id`.

    Centralises the 4-tuple check for write-side routes that today only
    validate (account, user, thread). Mirrors the SessionMismatch → 409
    convention used by `_build_chat_context`. Raises HTTPException with
    409 on mismatch, 403 on ACL denial, 404 on missing thread, 500 on
    unexpected store errors.

    Returns the loaded ChatThread when checks pass — callers can use it
    without an extra round-trip.
    """
    from console_threads import ThreadAccessDenied, ThreadNotFound

    try:
        thread = _thread_store().get_thread(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread_id,
        )
    except ThreadAccessDenied as exc:
        raise HTTPException(403, detail=str(exc)) from exc
    except ThreadNotFound as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    if (thread.session_id or "") != (session_id or ""):
        # 409 Conflict — the client's view of which thread it's writing
        # to disagrees with the server's. Same status code
        # `_build_chat_context` already returns for the same shape of
        # mismatch (see `SessionMismatch` handling around L1486).
        raise HTTPException(
            409,
            detail=(
                f"X-Session-Id {session_id!r} does not match thread.session_id "
                f"{thread.session_id!r} for thread {thread_id!r}. The SPA likely "
                "switched threads while this request was in flight."
            ),
        )
    return thread


def _require_task_in_session(
    *,
    account_id: str,
    user_id: str,
    session_id: str,
    task_id: str,
):
    """Fetch a task and assert it was created in `session_id`.

    Read-side variant — wrong session is 403 (refuse to disclose) rather
    than 409 (the client tried to write somewhere they shouldn't).
    Different status code is intentional so SPAs can distinguish "wrong
    thread in URL" (409 retry-after-switch) from "you're not allowed to
    see this task" (403 hard stop).
    """
    from console_tasks import TaskAccessDenied, TaskNotFound, get_task_store

    try:
        task = get_task_store().get(
            account_id=account_id,
            user_id=user_id,
            task_id=task_id,
        )
    except TaskAccessDenied as exc:
        raise HTTPException(403, detail=str(exc)) from exc
    except TaskNotFound as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    if (task.session_id or "") != (session_id or ""):
        raise HTTPException(
            403,
            detail=(
                f"task {task_id!r} was created in a different session; refusing "
                "to disclose status / stream / accept confirm from another session."
            ),
        )
    return task


def _serialize_file(record) -> dict[str, Any]:
    return {
        "file_id": record.file_id,
        "name": record.name,
        "mime_type": record.mime_type,
        "size_bytes": record.size_bytes,
        "sha256": record.sha256,
        "idriver_path": record.idriver_path,
        "session_id": record.session_id,
        "lifecycle": {
            "state": record.lifecycle.state.value,
            "parse_error": record.lifecycle.parse_error,
            "created_at": record.lifecycle.created_at.isoformat(),
            "updated_at": record.lifecycle.updated_at.isoformat(),
        },
        "share_scope": record.acl.share_scope.value,
        "owner": record.acl.owner_user_id,
    }


def _resolve_adapter(state: ConsoleState, capability_type: str):
    return {
        CapabilityType.MCP.value: state.mcp,
        CapabilityType.SKILLS_SANDBOX.value: state.sandbox,
        CapabilityType.FILE_QA.value: state.file_qa,
        CapabilityType.MULTIMODAL.value: state.multimodal,
    }.get(capability_type)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

import datetime as _dt  # noqa: E402

_BOOTED_AT = _dt.datetime.now(_dt.timezone.utc).isoformat()
# @deprecated — emitted in /api/health for SPA build-detection. No client
# currently reads this array; safe to drop in the next cleanup pass.
_BUILD_FEATURES = ["chat", "seed", "smoke", "stream"]


@router.get("/api/health")
async def health() -> dict[str, Any]:
    state = get_state()
    return {
        "status": "ok",
        "trace_id": get_current_trace_id(),
        "idriver_root": str(state.idriver_root),
        "active_subscribers": state.progress_bus.active_subscriber_count(),
        # ↓ @deprecated — initially shipped so the SPA could verify the
        # running server had specific routes. Nothing reads these fields
        # now (SPA discovers routes via /api/capabilities + /api/submit).
        # Kept for one release so external scripts don't 404 on the key
        # before being migrated to a versioned probe.
        "booted_at": _BOOTED_AT,
        "features": _BUILD_FEATURES,
        "routes": ["/api/chat/send", "/api/demo/seed", "/api/demo/smoke", "/api/adapter/run"],
    }


@router.get("/api/capabilities")
async def list_capabilities() -> dict[str, Any]:
    state = get_state()
    wired_types = {
        ctype
        for ctype in (
            CapabilityType.MCP.value,
            CapabilityType.SKILLS_SANDBOX.value,
            CapabilityType.FILE_QA.value,
            CapabilityType.MULTIMODAL.value,
        )
        if _resolve_adapter(state, ctype) is not None
    }
    out = []
    for cap in state.capability_registry.list():
        out.append(
            {
                "name": cap.name,
                "type": cap.type_value,
                "description": cap.description,
                "source": cap.source,
                "metadata": cap.metadata,
                # The UI uses this to disable capabilities that point at types
                # without a wired adapter (ai_search / enterprise_knowledge /
                # personal_task etc. — they're registered for planner visibility
                # but the executor adapter is still a Todo).
                "available": cap.type_value in wired_types,
            }
        )
    return {"capabilities": out, "wired_types": sorted(wired_types)}


@router.get("/api/observability/metrics")
async def observability_metrics() -> dict[str, Any]:
    return get_observability().snapshot()


@router.get("/api/observability/dashboard")
async def observability_dashboard() -> dict[str, Any]:
    return get_observability().dashboard()


@router.post("/api/files/upload")
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    share_scope: str = Form("private"),
) -> dict[str, Any]:
    state = get_state()
    account_id, user_id, session_id = _identity(request)
    data = await file.read()
    mime_type = file.content_type or mimetypes.guess_type(file.filename or "")[0] or "application/octet-stream"

    upload = state.ingest.register_upload(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        name=file.filename or "blob",
        mime_type=mime_type,
        data=data,
        share_scope=share_scope,
    )
    record = upload.record
    target_path = Path(record.idriver_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_bytes(data)

    try:
        updated = await state.ingest.parse_and_index(
            account_id=account_id,
            user_id=user_id,
            file_id=record.file_id,
        )
        return {"ok": True, "file": _serialize_file(updated)}
    except Exception as exc:
        logger.exception("parse failed for %s", record.file_id)
        return {
            "ok": True,
            "file": _serialize_file(record),
            "parse_error": str(exc),
        }


@router.get("/api/files")
async def list_files(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    state = get_state()
    account_id, user_id, session_id = _identity(request)
    records = state.metadata_store.list_for_user(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id if request.query_params.get("session") else "",
        limit=limit,
    )
    return {"files": [_serialize_file(r) for r in records]}


@router.delete("/api/files/{file_id}")
async def delete_file(file_id: str, request: Request) -> dict[str, Any]:
    state = get_state()
    account_id, user_id, _ = _identity(request)
    record = state.ingest.delete(
        account_id=account_id,
        user_id=user_id,
        file_id=file_id,
    )
    return {"ok": True, "file": _serialize_file(record)}


@router.get("/api/files/{file_id}/raw")
async def fetch_raw(file_id: str, request: Request):
    state = get_state()
    account_id, user_id, _ = _identity(request)
    record = state.metadata_store.get(
        file_id=file_id,
        account_id=account_id,
        user_id=user_id,
    )
    path = Path(record.idriver_path)
    if not path.exists():
        raise HTTPException(404, detail="bytes not found")
    return StreamingResponse(
        path.open("rb"),
        media_type=record.mime_type or "application/octet-stream",
    )


@router.post("/api/chat/send", deprecated=True)
async def chat_send(request: Request, body: dict[str, Any] = Body(...)) -> JSONResponse:
    """**@deprecated** — superseded by `POST /api/submit` + (for sync chat)
    `GET /api/chat/stream/{task_id}`.

    The SPA no longer calls this route. It's retained so:
      * older external scripts that hit `/api/chat/send` directly keep
        working through one release;
      * the routing/answer behaviour of `ChatOrchestrator.run` stays
        covered by `tests/test_console_chat_threads.py::ChatOrchestratorTests`.

    Removal target: once no external caller is observed in metrics, drop
    the route handler and the corresponding tests. Marked `deprecated=True`
    on the FastAPI route so it shows up greyed-out in /docs.

    Pipeline (unchanged):
      1. `TenantIntentRouter` classifies the prompt (no LLM).
      2. If intent maps to a wired adapter, dispatch it (file_qa auto-binds
         recent files; multimodal auto-binds latest image).
      3. Compose final answer: LLM-synthesize over citations when a model
         key is configured, otherwise hand back the adapter's rendered text.

    SSE timeline events: `task.started` → `step.transition(intent)` →
    `step.transition(adapter)` (when adapter ran) → `task.completed`.
    """
    import warnings

    warnings.warn(
        "/api/chat/send is deprecated; use /api/submit (+ /api/chat/stream/{tid} for sync streaming).",
        DeprecationWarning,
        stacklevel=2,
    )
    logger.warning(
        "event=route.deprecated route=/api/chat/send caller=%s", request.client.host if request.client else "?"
    )
    from console_chat import ChatOrchestrator

    state = get_state()
    account_id, user_id, session_id = _identity(request)
    prompt = str(body.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(400, detail="prompt required")
    task_id = str(body.get("task_id") or uuid.uuid4().hex)
    thread_id = str(body.get("thread_id") or "")
    trace_id = get_current_trace_id()
    start = time.perf_counter()

    orchestrator = ChatOrchestrator(state)
    bundle = await _build_chat_context(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        thread_id=thread_id,
        prompt=prompt,
    )
    turn = await orchestrator.run(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        task_id=task_id,
        prompt=prompt,
        bundle=bundle,
    )
    took_ms = (time.perf_counter() - start) * 1000
    get_observability().record_adapter_call(
        capability_type="chat",
        capability_name=turn.capability_name or turn.backend,
        state="completed",
        duration_ms=took_ms,
        citation_count=len(turn.citations),
    )
    # RFC 8594 / IETF draft-ietf-httpapi-deprecation-header style hint so
    # callers can see in their HTTP logs that this endpoint is going away.
    return JSONResponse(
        {
            "ok": True,
            "task_id": task_id,
            "mode": "chat",
            "trace_id": trace_id,
            "backend": turn.backend,
            "answer": turn.answer,
            "intent_type": turn.intent_type,
            "grounding_status": turn.grounding_status,
            "capability_name": turn.capability_name,
            "capability_type": turn.capability_type,
            "citations": turn.citations,
            "notes": turn.notes,
            "took_ms": round(took_ms, 1),
        },
        headers={
            "Deprecation": "true",
            "Link": '</api/submit>; rel="successor-version"',
            "Warning": '299 - "Use /api/submit + /api/chat/stream/{tid}"',
        },
    )


@router.post("/api/submit")
async def submit_route(request: Request, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Mockup of the driver's `/submit` task entry.

    Routes the prompt the same way `/api/chat/send` does, then picks one
    of {sync, task, confirm, clarify, unsupported}:

      * `sync`   → answer is returned immediately (current chat UX)
      * `task`   → returns task_id + status_url; a background simulator
                   advances the task through planning → running → done
      * `confirm` / `clarify` / `unsupported` → returns advisory + (for
                   confirm) a task_id the SPA can hit /confirm against

    The simulator is a placeholder. When the real task system lands,
    replace `MockTaskStore` and `simulate_task` with the production
    adapter — request/response shapes stay the same.
    """
    from console_chat import ChatOrchestrator
    from console_tasks import (
        decide_mode,
        get_task_store,
        simulate_task,
    )

    state = get_state()
    account_id, user_id, session_id = _identity(request)
    prompt = str(body.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(400, detail="prompt required")
    thread_id = str(body.get("thread_id") or "")
    force_mode = str(body.get("force_mode") or "").strip().lower()  # "task" | "sync" | ""

    # Diagnostic: an SPA that has X-Session-Id set (i.e. the user is in
    # a thread) but submits without a body.thread_id is bypassing the
    # 4-tuple isolation enforced by _build_chat_context. Legitimate
    # single-turn callers exist (CLI, scripts), so we WARN rather than
    # reject — gives ops a signal to chase silent SPA bugs.
    if not thread_id and session_id and session_id != "default-session":
        logger.warning(
            "event=submit.no_thread_id_but_has_session account_id=%s user_id=%s session_id=%s",
            account_id,
            user_id,
            session_id,
        )

    orchestrator = ChatOrchestrator(state)
    # Run the chat orchestrator first to obtain the routing decision; it
    # also runs any wired adapter inline. For sync mode we return the
    # answer right away. For task mode we discard the eager result, mint
    # a task, and replay a second orchestrator call inside the simulator
    # so the staged events are visible to the SPA.
    task_id_eager = uuid.uuid4().hex
    # SessionContextManager handles: scope check (account/user/session/
    # thread), history pull, current prompt as trailing user, optional
    # compaction. Returns `None` when no thread is in scope (single-turn
    # mode), which keeps the legacy /api/submit shape working.
    bundle = await _build_chat_context(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        thread_id=thread_id,
        prompt=prompt,
    )
    turn = await orchestrator.run(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        task_id=task_id_eager,
        prompt=prompt,
        bundle=bundle,
    )

    mode = (
        force_mode
        if force_mode in {"sync", "task"}
        else decide_mode(
            grounding_status=turn.grounding_status,
            intent_type=turn.intent_type,
            capability_type=turn.capability_type,
        )
    )

    base = {
        "ok": True,
        "intent_type": turn.intent_type,
        "grounding_status": turn.grounding_status,
        "capability_type": turn.capability_type,
        "capability_name": turn.capability_name,
        "backend": turn.backend,
        "notes": turn.notes,
        # Non-sensitive context metadata for the SPA so it can show "本
        # 次对话已压缩" badges + the observability layer can record token
        # usage. Original summary text never leaves the bundle — only ids
        # and counts surface here.
        "context": (
            {**bundle.to_metadata(), "session_id": session_id}
            if bundle is not None
            else {
                "session_id": session_id,
                "compacted": False,
                "checkpoint_id": "",
                "source_message_count": 0,
                "approx_input_tokens": 0,
                "policy_version": "",
            }
        ),
    }

    store = get_task_store()

    if mode == "sync":
        # Park the answer as a "running" task so the SPA can SSE-stream it
        # back. When `turn.deferred_llm` is set (direct_answer + LLM key
        # path), `answer` is intentionally empty: the SSE route below
        # opens a real `stream: true` chat-completion and forwards token
        # deltas so long-form generation no longer hits the blocking
        # 30 s timeout. Adapter paths still ship the eagerly-computed
        # answer, which the SSE route chunks for the same UX.
        task = store.create(
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            thread_id=thread_id,
            prompt=prompt,
            intent_type=turn.intent_type,
            grounding_status=turn.grounding_status,
            capability_type=turn.capability_type,
            capability_name=turn.capability_name,
            notes=list(turn.notes or []),
            answer=turn.answer or "",
            citations=list(turn.citations or []),
            status="running",
            deferred_llm=turn.deferred_llm,
        )
        return {
            **base,
            "mode": "sync",
            "task_id": task.task_id,
            "stream_url": f"/api/chat/stream/{task.task_id}",
            "answer": turn.answer,  # fallback for clients without streaming
            "citations": turn.citations,
        }

    task = store.create(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        thread_id=thread_id,
        prompt=prompt,
        intent_type=turn.intent_type,
        grounding_status=turn.grounding_status,
        capability_type=turn.capability_type,
        capability_name=turn.capability_name,
        notes=list(turn.notes or []),
        # Answer is fixed at creation time — the simulator just toggles
        # status. When the real task system lands it'll compute the
        # answer asynchronously, but the mockup uses the eager
        # orchestrator turn so the demo stays self-consistent.
        answer=turn.answer or "",
        citations=list(turn.citations or []),
    )

    if mode in {"confirm", "clarify", "unsupported"}:
        # Park the task in awaiting_* state; SPA decides next step.
        # `confirm` is the only one that actually resumes via /confirm.
        store.update_status(
            task.task_id,
            "awaiting_confirmation" if mode == "confirm" else f"awaiting_{mode}",
            f"router → {mode}",
        )
        return {
            **base,
            "mode": mode,
            "task_id": task.task_id,
            "guidance": "; ".join(turn.notes) if turn.notes else _default_guidance(mode),
            "confirm_url": f"/api/tasks/{task.task_id}/confirm" if mode == "confirm" else "",
            "status_url": f"/api/tasks/{task.task_id}/status",
        }

    # mode == "task" — the answer is already baked into the task record;
    # the simulator just advances status so the SPA sees the lifecycle.
    simulate_task(task.task_id, store=store)

    return {
        **base,
        "mode": "task",
        "task_id": task.task_id,
        "status_url": f"/api/tasks/{task.task_id}/status",
        "estimated_seconds": 3,
    }


def _default_guidance(mode: str) -> str:
    return {
        "confirm": "高风险操作需要用户确认后才能执行。",
        "clarify": "请补充关键信息（目标 / 范围 / 期望输出）后重试。",
        "unsupported": "当前租户未启用该能力；请联系管理员开通或换一种问法。",
    }.get(mode, "")


@router.get("/api/tasks/{task_id}/status")
async def task_status_route(task_id: str, request: Request) -> dict[str, Any]:
    account_id, user_id, session_id = _identity(request)
    task = _require_task_in_session(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        task_id=task_id,
    )
    return {"ok": True, "task": task.to_dict()}


@router.post("/api/tasks/{task_id}/confirm")
async def task_confirm_route(task_id: str, request: Request) -> dict[str, Any]:
    from console_chat import ChatOrchestrator
    from console_tasks import get_task_store, simulate_task

    account_id, user_id, session_id = _identity(request)
    # Session check fires BEFORE status check so a wrong-session client
    # can't probe task lifecycle by trying to confirm.
    task = _require_task_in_session(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        task_id=task_id,
    )
    store = get_task_store()
    if task.status != "awaiting_confirmation":
        raise HTTPException(409, detail=f"task is in {task.status!r}, not awaiting_confirmation")

    state = get_state()
    orchestrator = ChatOrchestrator(state)
    # Re-run routing now that user has confirmed — answer wasn't baked in
    # for confirm-mode tasks (we parked them awaiting decision).
    bundle = await _build_chat_context(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        thread_id=getattr(task, "thread_id", "") or "",
        prompt=task.prompt,
    )
    again = await orchestrator.run(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        task_id=task.task_id,
        prompt=task.prompt,
        bundle=bundle,
    )
    with store._lock:  # type: ignore[reportPrivateUsage]
        t = store._tasks[task_id]
        t.answer = again.answer or ""
        t.citations = list(again.citations or [])
    store.update_status(task_id, "submitted", "user confirmed, resuming")
    simulate_task(task_id, store=store)
    return {"ok": True, "task": store.get(account_id=account_id, user_id=user_id, task_id=task_id).to_dict()}


@router.post("/api/tasks/{task_id}/cancel")
async def task_cancel_route(task_id: str, request: Request) -> dict[str, Any]:
    from console_tasks import TaskAccessDenied, TaskNotFound, get_task_store

    account_id, user_id, _ = _identity(request)
    store = get_task_store()
    try:
        task = store.get(account_id=account_id, user_id=user_id, task_id=task_id)
    except TaskAccessDenied as exc:
        raise HTTPException(403, detail=str(exc)) from exc
    except TaskNotFound as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    if task.status in {"completed", "failed", "canceled"}:
        return {"ok": True, "task": task.to_dict()}
    store.update_status(task_id, "canceled", "user canceled")
    return {"ok": True, "task": store.get(account_id=account_id, user_id=user_id, task_id=task_id).to_dict()}


@router.get("/api/chat/stream/{task_id}")
async def chat_stream_route(task_id: str, request: Request):
    """SSE stream the sync-mode answer.

    Two modes:
      * `task.deferred_llm` set  → open a real `stream: true` chat
        completion to the configured LLM and forward each token delta as
        an `event: chunk`. Used for the direct_answer path so 60-180 s
        long-form generations no longer time out at the 30 s blocking
        boundary.
      * `task.deferred_llm` unset → chunk the eagerly-computed
        `task.answer` ~28 chars at a time. Used for adapter results
        (file_qa / multimodal / etc.) where the answer is fully formed
        at submit time.

    Wire format is identical in both modes — the SPA reader doesn't need
    to know which branch fired.
    """
    import asyncio
    import json

    from console_chat import _llm_chat_stream, _llm_config
    from console_tasks import get_task_store
    from fastapi.responses import StreamingResponse

    account_id, user_id, session_id = _identity(request)
    # Session check: a client that switched threads mid-stream-open used
    # to silently receive the OLD thread's tokens because we only checked
    # (account, user). Now refuse.
    task = _require_task_in_session(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        task_id=task_id,
    )
    store = get_task_store()

    is_deferred = bool(task.deferred_llm)
    answer = task.answer or "(no response)"
    chunk_size = 28

    async def gen():
        # Initial event lets the client confirm the connection landed +
        # know roughly how much text to expect.
        meta = {
            "task_id": task.task_id,
            "intent_type": task.intent_type,
            "grounding_status": task.grounding_status,
            "capability_name": task.capability_name,
            "capability_type": task.capability_type,
            # `length` is only meaningful for cached replays. For the
            # deferred-LLM branch we don't know the final length until
            # the stream completes, so report 0.
            "length": 0 if is_deferred else len(answer),
            "streaming": "live" if is_deferred else "cached",
        }
        yield f"event: ready\ndata: {json.dumps(meta, ensure_ascii=False)}\n\n"

        if is_deferred:
            # Real streaming branch — fetch model/key from env at stream
            # time so a key rotation between submit and stream still
            # works, and so the key never lives on the task object.
            payload = task.deferred_llm or {}
            messages = list(payload.get("messages") or [])
            llm_key, llm_base, llm_model = _llm_config()
            accumulated_parts: list[str] = []
            # Auto-continue safety net: if the model still reports
            # `finish_reason="length"` after our generous default
            # max_tokens (16384), append a "请接着上面继续写" turn and
            # call again. Streams concatenate into the SAME chunk stream
            # — the SPA sees one bubble, the user just sees more text
            # flowing in. Hard-capped at 2 extra continuations to avoid
            # runaway costs on a misbehaving model.
            MAX_AUTO_CONTINUES = 2
            continued = 0
            client_disconnected = False
            if not llm_key:
                fallback = "（未配置 LLM key — 请设置 MODEL_AGENT_API_KEY）"
                accumulated_parts.append(fallback)
                yield f"event: chunk\ndata: {json.dumps({'text': fallback}, ensure_ascii=False)}\n\n"
            else:
                while True:
                    part_text_chunks: list[str] = []
                    last_finish_reason: str | None = None
                    try:
                        async for piece, finish_reason in _llm_chat_stream(
                            messages=messages,
                            llm_key=llm_key,
                            llm_base=llm_base,
                            llm_model=llm_model,
                        ):
                            if piece:
                                part_text_chunks.append(piece)
                                yield f"event: chunk\ndata: {json.dumps({'text': piece}, ensure_ascii=False)}\n\n"
                            if finish_reason:
                                last_finish_reason = finish_reason
                            # Disconnect detection: stop streaming if the
                            # client went away. We DO break the LLM call
                            # too — no point spending tokens on a stream
                            # nobody will read.
                            if await request.is_disconnected():
                                client_disconnected = True
                                break
                    except Exception as exc:
                        logger.warning(
                            "event=chat_stream.deferred_failed task_id=%s err_class=%s err=%s",
                            task_id,
                            exc.__class__.__name__,
                            str(exc)[:200],
                        )
                        break
                    part_text = "".join(part_text_chunks)
                    if part_text:
                        accumulated_parts.append(part_text)
                    # Decide whether to auto-continue. Only when the
                    # model itself signalled "length" (it wanted to
                    # write more) AND we have headroom on the auto-
                    # continue budget AND the client is still listening.
                    if last_finish_reason == "length" and continued < MAX_AUTO_CONTINUES and not client_disconnected:
                        continued += 1
                        logger.info(
                            "event=chat_stream.auto_continue task_id=%s continued=%d/%d",
                            task_id,
                            continued,
                            MAX_AUTO_CONTINUES,
                        )
                        # Feed the partial answer back so the model can
                        # pick up where it left off. The "请接着" prompt
                        # is plain Chinese instruction; the model treats
                        # it as a user follow-up.
                        messages = list(messages) + [
                            {"role": "assistant", "content": part_text},
                            {"role": "user", "content": "请接着上面截断的位置继续写完，不要重复已写过的内容。"},
                        ]
                        continue
                    break
            final_text = "".join(accumulated_parts) or "（LLM 调用失败）"
            store.finish(
                task_id,
                status="completed",
                answer=final_text,
                citations=list(task.citations or []),
            )
            done_payload = json.dumps(
                {"text": final_text, "continued": continued},
                ensure_ascii=False,
            )
            yield f"event: done\ndata: {done_payload}\n\n"
            return

        # Cached replay — tuned to look like a fast LLM stream.
        for i in range(0, len(answer), chunk_size):
            piece = answer[i : i + chunk_size]
            yield f"event: chunk\ndata: {json.dumps({'text': piece}, ensure_ascii=False)}\n\n"
            await asyncio.sleep(0.04)
            if await request.is_disconnected():
                return
        store.finish(task_id, status="completed", answer=answer, citations=list(task.citations or []))
        yield f"event: done\ndata: {json.dumps({'text': answer}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/api/adapter/run")
async def run_adapter(
    request: Request,
    body: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    state = get_state()
    account_id, user_id, session_id = _identity(request)
    capability_type = str(body.get("capability_type") or "").strip()
    capability_name = str(body.get("capability_name") or "").strip()
    prompt = str(body.get("prompt") or "").strip()
    metadata = dict(body.get("metadata") or {})
    trace_id = get_current_trace_id()
    metadata.setdefault("trace_id", trace_id)
    if not capability_type:
        raise HTTPException(400, detail="capability_type required")

    adapter = _resolve_adapter(state, capability_type)
    if adapter is None:
        raise HTTPException(404, detail=f"no adapter for capability_type={capability_type!r}")

    capability = state.capability_registry.get(capability_name) or CapabilityDescriptor(
        name=capability_name or capability_type,
        type=(
            CapabilityType(capability_type) if capability_type in {c.value for c in CapabilityType} else capability_type
        ),
    )

    task_id = str(body.get("task_id") or uuid.uuid4().hex)
    step_id = str(body.get("step_id") or "1")
    adapter_request = AdapterRequest(
        capability=capability,
        task_id=task_id,
        step_id=step_id,
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        root_goal=prompt,
        task_prompt=prompt,
        context="",
        deps=[],
        metadata=metadata,
    )

    bus = state.progress_bus
    await bus.publish(
        ProgressEvent(
            event_type="task.started",
            account_id=account_id,
            task_id=task_id,
            status="running",
            payload={"capability_type": capability_type, "capability_name": capability_name},
            trace_id=trace_id,
        )
    )
    await bus.publish(
        ProgressEvent(
            event_type="step.transition",
            account_id=account_id,
            task_id=task_id,
            step_id=step_id,
            status="running",
            capability_type=capability_type,
            capability_name=capability_name,
            trace_id=trace_id,
        )
    )
    start = time.perf_counter()
    try:
        result = await adapter.execute(adapter_request)
        record_adapter_result(
            capability_type=capability_type,
            capability_name=capability_name or capability.name,
            result=result,
            duration_ms=(time.perf_counter() - start) * 1000,
        )
        await bus.publish(
            ProgressEvent(
                event_type="step.transition",
                account_id=account_id,
                task_id=task_id,
                step_id=step_id,
                status=str(result.get("state") or "completed"),
                capability_type=capability_type,
                capability_name=capability_name,
                payload={"artifact_id": result.get("artifact_id", "")},
                trace_id=trace_id,
            )
        )
        await bus.publish(
            ProgressEvent(
                event_type="task.completed",
                account_id=account_id,
                task_id=task_id,
                status=str(result.get("state") or "completed"),
                trace_id=trace_id,
            )
        )
        return {"ok": True, "task_id": task_id, "trace_id": trace_id, "result": result}
    except Exception as exc:
        get_observability().record_adapter_call(
            capability_type=capability_type,
            capability_name=capability_name or capability.name,
            state="failed",
            duration_ms=(time.perf_counter() - start) * 1000,
        )
        await bus.publish(
            ProgressEvent(
                event_type="task.completed",
                account_id=account_id,
                task_id=task_id,
                status="failed",
                payload={"error": str(exc)[:512]},
                trace_id=trace_id,
            )
        )
        raise HTTPException(500, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# One-click demo seeds: keep the console useful even before the user uploads
# anything or knows which capability_name maps to which adapter.
# ---------------------------------------------------------------------------

# Demo seed content. The goal: a single click drops realistic-looking
# enterprise documents into the user's workspace so they can immediately
# exercise file_qa + multimodal without authoring fixtures themselves.
#
# Each text file is ≥1.5 KB and covers multiple Q&A-friendly facets
# (parties, payment terms, SLA, termination, dates, risks, etc.) so a
# wide range of queries hits real chunks instead of "0 relevant
# chunks found". The image is a real 128×128 bar chart (not 1×1) so
# vision APIs that enforce a minimum dimension (e.g. ARK's 14px
# minimum) accept it and the multimodal call returns a useful caption.

_SUPPLIER_CONTRACT_MD = """\
# Master Services Agreement — VendorA · Acme Co.

**Effective Date:** 2026-01-15  ·  **Term:** 24 months  ·  **Auto-renews:** unless
either party gives 60-day written notice.

This Master Services Agreement (MSA) governs all professional services
purchased from **VendorA Inc.** ("Vendor") by **Acme Co.** ("Customer")
under the order forms referencing this document.

## 1. Pricing & Payment Terms

- **Standard rate:** USD 145 / engineer-hour.
- **Volume discount:** 8% off on monthly invoices exceeding USD 50,000.
- **Payment terms:** Net 30 days from invoice date.
- **Early-settlement discount:** 2% if paid within 10 calendar days.
- **Late fee:** 1.5% per month on overdue balances.
- All prices are exclusive of VAT and other applicable taxes.

## 2. Service Level Agreement

- **Monthly uptime commitment:** 99.5% measured on 5-minute intervals.
- **Service credits:** 10% of monthly fee when uptime drops to 99.0%–99.5%; 25% below 99.0%; 50% below 95.0%.
- **Incident response:** P1 acknowledgement within 15 minutes; P1 workaround within 4 hours; P2 within 8 business hours.
- **Maintenance windows:** Tuesdays 02:00–04:00 UTC, excluded from uptime calculation.

## 3. Confidentiality & Data Handling

Each party will protect the other's confidential information using at
least the same care it applies to its own. Customer data is stored in
AWS `us-west-2` and `eu-central-1` regions; cross-region replication is
opt-in via order form. Vendor will notify Customer of any confirmed
data incident within **72 hours** of discovery.

## 4. Termination

- **For convenience:** Either party may terminate the MSA with
  **60 days written notice**, effective at the end of the then-current
  billing period.
- **For cause:** Either party may terminate immediately upon a material
  breach that remains uncured 30 days after written notice.
- **Survival:** Sections 3 (Confidentiality), 5 (IP), and 6 (Liability)
  survive termination.

## 5. Intellectual Property

Customer retains ownership of all pre-existing IP and any deliverables
authored exclusively for Customer. Vendor retains ownership of its
generic frameworks, libraries, and methodologies used to deliver the
services.

## 6. Limitation of Liability

Each party's aggregate liability under this MSA is capped at **12 months
of fees** paid in the preceding 12-month period. Neither party is liable
for indirect, consequential, or punitive damages. The cap does not
apply to confidentiality breaches, IP infringement, or gross negligence.

## 7. Renewal & Price Adjustments

- The MSA auto-renews for additional 12-month terms.
- Vendor may adjust standard rates with **90 days written notice**, but no
  more than once per 12-month period and no more than CPI + 3%.

---

*Signed by:* J. Doe (CFO, Acme Co.) · M. Smith (VP Sales, VendorA Inc.)
"""

_PROJECT_NOTES_TXT = """\
Project Phoenix — Kick-off Notes
================================

Date:    2026-02-03
Owner:   Alice (Eng Lead)
Sponsor: Carlos (CTO)
Slack:   #phoenix
Next review: 2026-06-15

Objective
---------
Migrate the legacy reporting pipeline from MySQL + cron to a cloud-
native stack (PostgreSQL 16 + Airflow 2.10 + dbt 1.7) by end of Q3.
The migration must complete with zero downtime for the daily 06:00
UTC executive dashboard.

Scope
-----
- Replace 47 cron scripts with Airflow DAGs.
- Re-platform 12 reporting marts onto Postgres + dbt models.
- Cut over the executive dashboard backend; the frontend is untouched.
- Establish data quality SLOs and on-call rotation.

Out of Scope
------------
- The customer-facing analytics product (separate workstream).
- Anything written in legacy Perl (frozen, sunset Q4 2026).

Risks
-----
- **Vendor lock-in:** mitigated via an abstract storage interface so we
  could swap from RDS Postgres to self-managed PG in <2 weeks.
- **Data-quality drift during cutover:** double-write for 14 days,
  then compare row counts + checksums.
- **On-call gap:** new Postgres + Airflow expertise is thin; budget
  approved for two senior hires in Q2.
- **Vendor renegotiation:** the VendorA support contract under MSA
  renews on 2026-04-30; revisit pricing in Q3.

Open Questions
--------------
1. Should we standardize on dbt's incremental_strategy = "merge" or
   stick with "delete+insert"? (Decision needed by 2026-03-15.)
2. Storage cost projection for Q4 — Carlos asked for a sensitivity
   analysis assuming +30% data volume.
3. Do we sunset the MySQL replica before or after the Q2 audit?
   Audit team prefers after; eng prefers before.

Action Items
------------
- [Alice]  Publish target architecture diagram by 2026-02-17.
- [Carlos] Approve hiring requisitions by 2026-02-10.
- [Bob]    Draft data quality SLO doc, share with stakeholders 2026-02-24.
- [Diana]  Schedule risk review with InfoSec, target 2026-03-03.

Decisions Logged
----------------
- 2026-02-03: Default region = aws-us-east-1, DR replica in eu-west-1.
- 2026-02-03: Cutover window = Friday 22:00–02:00 UTC, four cutover candidates between 2026-08 and 2026-09.
"""

_RELEASE_NOTES_MD = """\
# Acme Platform v3.2.0 — Release Notes

**Release date:** 2026-03-12  ·  **Build:** acme-platform-3.2.0-build.482
**Compatibility:** API v3 (v2 deprecated, sunset 2026-09-01)

## Highlights

- **Streaming chat** on the assistant API — completions now stream
  token-by-token via Server-Sent Events. Latency to first token drops
  from ~1.8 s to ~280 ms on average.
- **Per-tenant rate limits** are now configurable in the Admin Console
  (previously hard-coded at 100 req/min/account).
- **Audit log retention** extended from 90 days to **365 days** for
  Enterprise customers; existing Pro plans remain at 90 days.

## ⚠ Breaking Changes

1. **`POST /v3/assistant/chat`** now requires the `Accept: text/event-stream`
   header. Calls without it return HTTP 406. To keep the old behavior,
   send `Accept: application/json`; the response will be the legacy
   non-streaming envelope.
2. **Webhook payload schema:** the field `event_type` is renamed to
   `event.type`. v2 consumers can opt in to legacy payload via the
   `webhook.legacy_schema=true` flag on the endpoint registration.
3. **SDK minimum version:** Python SDK ≥ 4.0, Node SDK ≥ 5.0. Older
   SDKs will error on startup.

## New Features

- File attachments up to **50 MB** (was 10 MB) on the assistant API.
- Vision input via `image_url` in the chat content array, OpenAI-compatible.
- Markdown + LaTeX rendering in conversation history exports.
- Bulk-import users via CSV from the Admin Console.

## Bug Fixes

- Fixed a race where parallel calls to `/v3/files/upload` could leak a
  bearer token into the request log when retries fired at 60+s.
- Fixed the SLO dashboard counting maintenance windows toward downtime.
- Fixed Chinese tokenizer producing one token per ideograph run
  (queries like "项目筹备会议" never matched chunks containing the
  same characters); now emits char unigrams + bigrams.

## Migration Guide

For most customers the upgrade is non-breaking if you:
1. Bump SDK to ≥ 4.0 (Python) / ≥ 5.0 (Node).
2. Re-register webhooks (one-time) to pick up the v3 event payload.
3. Test streaming chat against a staging tenant before production
   rollout.

A migration tool `acme-migrate-3.2` is available; it inspects your
integration code and produces a diff. See `docs/migration/3.2.md`.

## Known Issues

- `pdf` parser sometimes mis-orders columns on landscape pages with
  more than 4 columns. Workaround: pass `?layout=hint:two-column` until
  3.2.1.
- Streaming chat on the JS SDK can drop the last chunk when the client
  disconnects mid-stream; fix lands in 3.2.1 (ETA 2026-03-26).

## Deprecation Calendar

| Surface | Deprecated in | Sunset in |
|---|---|---|
| API v2 | 3.0.0 | 2026-09-01 |
| Python SDK 3.x | 3.2.0 | 2026-12-01 |
| Webhook v1 payload | 3.2.0 | 2027-01-01 |
"""


@functools.lru_cache(maxsize=1)
def _demo_chart_png_bytes() -> bytes:
    """Generate a 128x128 bar-chart PNG with stdlib only.

    Replaces the original 1x1 transparent PNG that ARK's vision API
    refused (minimum dimension 14×14) and that vision models couldn't
    describe anyway. Four colored bars on a near-white background look
    enough like "a Q1 revenue chart" for the multimodal demo to land —
    vision models reliably caption it as "bar chart with four bars".

    Built without PIL / numpy / matplotlib so we keep the demo seed
    self-contained. Cached via lru_cache because the bytes are
    deterministic and the encode is ~10–20 ms.
    """
    import struct
    import zlib

    width = 128
    height = 128
    bg = (245, 245, 247, 255)
    axis = (180, 180, 188, 255)
    palette = [
        (37, 99, 235, 255),  # blue
        (16, 185, 129, 255),  # green
        (245, 158, 11, 255),  # amber
        (139, 92, 246, 255),  # purple
    ]
    # Bar heights in pixels — looks like a slightly growing quarterly trend.
    bars = [70, 95, 80, 110]
    bar_width = 20
    spacing = 8
    total_bar_extent = len(bars) * bar_width + (len(bars) - 1) * spacing
    start_x = (width - total_bar_extent) // 2
    baseline_y = height - 12  # axis line

    # Initialize pixel grid with the background color. The explicit
    # `int(v)` cast inside the comprehension dodges pyright's overzealous
    # narrowing of the tuple ints to `Literal[245, 247, 255]` — without
    # it, every later `set_pixel` assignment would be a type error
    # because we can't assign `Literal[37, 16, 245, ...]` into a slot
    # narrowed to `Literal[245, 247, 255]`.
    bg_row: list[int] = [int(v) for v in bg] * width
    pixels: list[list[int]] = [list(bg_row) for _ in range(height)]

    def set_pixel(x: int, y: int, rgba: tuple[int, int, int, int]) -> None:
        if 0 <= x < width and 0 <= y < height:
            base = x * 4
            r, g, b, a = rgba
            pixels[y][base] = r
            pixels[y][base + 1] = g
            pixels[y][base + 2] = b
            pixels[y][base + 3] = a

    # X-axis baseline (2 px tall for visibility).
    for x in range(width):
        set_pixel(x, baseline_y, axis)
        set_pixel(x, baseline_y + 1, axis)
    # Y-axis on the left.
    for y in range(8, baseline_y + 2):
        set_pixel(start_x - 6, y, axis)
        set_pixel(start_x - 5, y, axis)

    # Draw the bars.
    for index, bar_height in enumerate(bars):
        x0 = start_x + index * (bar_width + spacing)
        color = palette[index % len(palette)]
        for x in range(x0, x0 + bar_width):
            for y in range(baseline_y - bar_height, baseline_y):
                set_pixel(x, y, color)

    # Encode the pixel buffer into PNG IDAT chunks.
    raw = bytearray()
    for row in pixels:
        raw.append(0)  # PNG filter type "none"
        raw.extend(row)

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)  # 8-bit RGBA, no interlace
    idat = zlib.compress(bytes(raw), level=9)
    return signature + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


_SEED_FILES: list[dict[str, Any]] = [
    {
        "name": "supplier_contract.md",
        "mime_type": "text/markdown",
        "content": _SUPPLIER_CONTRACT_MD,
    },
    {
        "name": "project_notes.txt",
        "mime_type": "text/plain",
        "content": _PROJECT_NOTES_TXT,
    },
    {
        "name": "release_notes_v3_2.md",
        "mime_type": "text/markdown",
        "content": _RELEASE_NOTES_MD,
    },
    {
        "name": "revenue_chart_q1.png",
        "mime_type": "image/png",
        # Generated lazily — see _demo_chart_png_bytes.
        "content_callable": _demo_chart_png_bytes,
    },
]


def _seed_bytes(spec: dict[str, Any]) -> bytes:
    callable_factory = spec.get("content_callable")
    if callable(callable_factory):
        produced = callable_factory()
        if isinstance(produced, bytes):
            return produced
        # Defensive: shouldn't happen for our own seed specs, but if a
        # caller wires a misbehaving factory we degrade to empty bytes
        # so the upload pipeline still runs.
        return b""
    if "content_b64" in spec:
        import base64

        return base64.b64decode(spec["content_b64"])
    return str(spec.get("content", "")).encode("utf-8")


@router.post("/api/demo/seed")
async def demo_seed(request: Request) -> dict[str, Any]:
    """Drop a small fixture of files into the current identity's workspace.

    Lets a first-time user click one button and immediately have something
    to ask file_qa / multimodal about. Per-file errors are returned in the
    `errors` list instead of bubbling up as 500 — partial success is more
    useful than "everything failed" when one file can't be written / parsed.
    """
    state = get_state()
    account_id, user_id, session_id = _identity(request)
    created: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for spec in _SEED_FILES:
        data = _seed_bytes(spec)
        try:
            upload = state.ingest.register_upload(
                account_id=account_id,
                user_id=user_id,
                session_id=session_id,
                name=spec["name"],
                mime_type=spec["mime_type"],
                data=data,
            )
            target = Path(upload.record.idriver_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        except PermissionError as exc:
            errors.append(
                {
                    "name": spec["name"],
                    "stage": "write_bytes",
                    "error": f"PermissionError: {exc}; check SUPERVISOR_FILES_IDRIVER_ROOT is writable",
                }
            )
            continue
        except Exception as exc:
            errors.append(
                {
                    "name": spec["name"],
                    "stage": "register_upload",
                    "error": f"{exc.__class__.__name__}: {exc}",
                }
            )
            continue
        try:
            updated = await state.ingest.parse_and_index(
                account_id=account_id,
                user_id=user_id,
                file_id=upload.record.file_id,
            )
            created.append(_serialize_file(updated))
        except Exception as exc:
            # Keep the record but mark the parse error so the UI can show it.
            created.append(_serialize_file(upload.record))
            errors.append(
                {
                    "name": spec["name"],
                    "stage": "parse_and_index",
                    "error": f"{exc.__class__.__name__}: {exc}",
                }
            )
    return {"ok": True, "created": created, "errors": errors, "idriver_root": str(state.idriver_root)}


@router.post("/api/demo/smoke")
async def demo_smoke(request: Request) -> dict[str, Any]:
    """Run a one-shot call against every wired adapter so the user can see
    what each capability produces without typing anything.

    For file_qa / multimodal we pick the most recent compatible file in the
    user's workspace; if none exists we surface a friendly skip reason
    instead of failing the whole batch.
    """
    state = get_state()
    account_id, user_id, session_id = _identity(request)
    files = state.metadata_store.list_for_user(
        account_id=account_id,
        user_id=user_id,
        limit=20,
    )
    text_file = next((f for f in files if f.mime_type and not f.mime_type.startswith("image/")), None)
    image_file = next((f for f in files if f.mime_type and f.mime_type.startswith("image/")), None)

    plan: list[dict[str, Any]] = [
        {
            "label": "MCP · demo.echo",
            "type": CapabilityType.MCP.value,
            "name": "demo.echo",
            "metadata": {"arguments": {"text": "smoke test"}},
            "prompt": "smoke test",
        },
        {
            "label": "Sandbox · echo",
            "type": CapabilityType.SKILLS_SANDBOX.value,
            "name": "echo",
            "metadata": {"skill_id": "echo", "inputs": {"text": "hello from smoke"}},
            "prompt": "hello from smoke",
        },
    ]
    if text_file is not None:
        plan.append(
            {
                "label": f"FileQA · {text_file.name}",
                "type": CapabilityType.FILE_QA.value,
                "name": "file_qa",
                "metadata": {
                    "mode": "explicit_files",
                    "file_ids": [text_file.file_id],
                    "question": "payment terms",
                },
                "prompt": "payment terms",
            }
        )
    else:
        plan.append({"label": "FileQA", "skipped": "no text/markdown file uploaded; run /api/demo/seed first"})

    if image_file is not None:
        plan.append(
            {
                "label": f"Multimodal · {image_file.name}",
                "type": CapabilityType.MULTIMODAL.value,
                "name": "multimodal",
                "metadata": {"file_id": image_file.file_id, "question": "describe the chart"},
                "prompt": "describe the chart",
            }
        )
    else:
        plan.append({"label": "Multimodal", "skipped": "no image file uploaded; run /api/demo/seed first"})

    results: list[dict[str, Any]] = []
    for entry in plan:
        if "skipped" in entry:
            results.append({"label": entry["label"], "skipped": entry["skipped"]})
            continue
        adapter = _resolve_adapter(state, entry["type"])
        if adapter is None:
            results.append({"label": entry["label"], "skipped": f"no adapter for {entry['type']}"})
            continue
        capability = state.capability_registry.get(entry["name"]) or CapabilityDescriptor(
            name=entry["name"],
            type=entry["type"],
        )
        task_id = str(uuid.uuid4().hex)
        adapter_request = AdapterRequest(
            capability=capability,
            task_id=task_id,
            step_id="1",
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            root_goal=entry.get("prompt", ""),
            task_prompt=entry.get("prompt", ""),
            context="",
            deps=[],
            metadata=entry["metadata"],
        )
        try:
            result = await adapter.execute(adapter_request)
            results.append(
                {
                    "label": entry["label"],
                    "state": result.get("state"),
                    "result": result.get("result"),
                    "metadata": result.get("metadata"),
                    "task_id": task_id,
                }
            )
        except Exception as exc:
            results.append(
                {
                    "label": entry["label"],
                    "state": "failed",
                    "result": str(exc)[:512],
                }
            )
    return {"ok": True, "results": results}


# ---------------------------------------------------------------------------
# Thread & project persistence — used by the left sidebar for "my chats".
# ---------------------------------------------------------------------------


def _serialize_thread(thread) -> dict[str, Any]:
    return {
        "thread_id": thread.thread_id,
        "account_id": thread.account_id,
        "user_id": thread.user_id,
        "project_id": thread.project_id,
        "title": thread.title,
        # Each thread owns its session_id; the SPA syncs the topbar input
        # to this on switch so file uploads / file_qa session_recent /
        # orchestrator state stay scoped to the active conversation.
        "session_id": getattr(thread, "session_id", "") or thread.thread_id,
        "created_at": thread.created_at,
        "updated_at": thread.updated_at,
        "last_message_at": thread.last_message_at,
    }


def _serialize_message(message) -> dict[str, Any]:
    return {
        "message_id": message.message_id,
        "thread_id": message.thread_id,
        "role": message.role,
        "content": message.content,
        "citations": message.citations,
        "metadata": message.metadata,
        "created_at": message.created_at,
    }


def _serialize_project(project) -> dict[str, Any]:
    return {
        "project_id": project.project_id,
        "account_id": project.account_id,
        "name": project.name,
        "description": project.description,
        "capability_allowlist": project.capability_allowlist,
        "created_at": project.created_at,
    }


def _thread_store():
    from console_threads import get_thread_store

    return get_thread_store()


# Singleton-ish session context manager. We rebuild it whenever the
# thread store singleton is reset (tests call `reset_thread_store()` —
# see `_reset_session_context_manager`).
_CONTEXT_MANAGER = None
_CONTEXT_SUMMARIZER = None


def _set_session_summarizer(summarizer) -> None:
    """Test hook: inject a deterministic summarizer.

    Set BEFORE the first `/api/submit` request so the manager picks it
    up. Pass `None` to revert to the default `NoopSummarizer`."""
    global _CONTEXT_SUMMARIZER, _CONTEXT_MANAGER
    _CONTEXT_SUMMARIZER = summarizer
    _CONTEXT_MANAGER = None


def _reset_session_context_manager() -> None:
    global _CONTEXT_MANAGER
    _CONTEXT_MANAGER = None


def _default_summarizer():
    """Pick a summarizer based on env + key availability.

    Selection rules:
      * `SUPERVISOR_CONTEXT_SUMMARIZER=noop` → `NoopSummarizer` always
        (useful for tests + sensitive environments where we explicitly
        don't want LLM round-trips).
      * Otherwise, if a real `MODEL_AGENT_API_KEY` is configured (i.e.
        not empty and not the local-dev placeholder), use the
        `LLMSummarizer`.
      * Otherwise fall back to `NoopSummarizer`. This keeps the runtime
        honest about not having a real compactor.
    """
    from session_context import NoopSummarizer

    mode = (os.getenv("SUPERVISOR_CONTEXT_SUMMARIZER") or "llm").strip().lower()
    if mode == "noop":
        return NoopSummarizer()

    key = (os.getenv("CONSOLE_CHAT_LLM_KEY") or os.getenv("MODEL_AGENT_API_KEY") or "").strip()
    if not key or key in {"local-dev-placeholder", "local-dev"}:
        return NoopSummarizer()

    from session_summarizer import LLMSummarizer

    return LLMSummarizer()


def _session_context_manager():
    """Build a fresh manager bound to the live thread store + summarizer.

    Originally cached as a singleton, but tests reset the store global
    directly (`console_threads._STORE = None`) so a cached manager kept
    a reference to the dead store and 404'd on every lookup. Manager
    construction is cheap — we just rebuild each call."""
    from session_context import SessionContextManager, SessionContextPolicy

    summarizer = _CONTEXT_SUMMARIZER if _CONTEXT_SUMMARIZER is not None else _default_summarizer()
    return SessionContextManager(
        thread_store=_thread_store(),
        policy=SessionContextPolicy.from_env(),
        summarizer=summarizer,
    )


async def _build_chat_context(
    *,
    account_id: str,
    user_id: str,
    session_id: str,
    thread_id: str,
    prompt: str,
):
    """Build the bundle (or `None` when no thread is in scope).

    Wraps the manager so callers get one consistent place to handle
    `SessionMismatch` → 409 / `ThreadAccessDenied` → 403.
    """
    if not thread_id:
        return None
    from console_threads import ThreadAccessDenied, ThreadNotFound
    from session_context import SessionMismatch

    try:
        return await _session_context_manager().build_context(
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            thread_id=thread_id,
            current_prompt=prompt,
        )
    except SessionMismatch as exc:
        # Mismatched session header vs persisted thread session — refuse
        # the request rather than silently routing into the wrong scope.
        raise HTTPException(409, detail=str(exc)) from exc
    except ThreadAccessDenied as exc:
        raise HTTPException(403, detail=str(exc)) from exc
    except ThreadNotFound as exc:
        raise HTTPException(404, detail=str(exc)) from exc


@router.get("/api/threads")
async def list_threads_route(request: Request) -> dict[str, Any]:
    account_id, user_id, _ = _identity(request)
    project_id = request.query_params.get("projectId") or ""
    threads = _thread_store().list_threads(
        account_id=account_id,
        user_id=user_id,
        project_id=project_id,
    )
    return {"threads": [_serialize_thread(t) for t in threads]}


@router.post("/api/threads")
async def create_thread_route(request: Request, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    account_id, user_id, _ = _identity(request)
    project_id = str(body.get("project_id") or "")
    title = str(body.get("title") or "")
    # Caller-supplied session_id is rare (mostly tests); default path lets
    # the store mint a unique session_id per thread.
    session_id = str(body.get("session_id") or "")
    thread = _thread_store().create_thread(
        account_id=account_id,
        user_id=user_id,
        project_id=project_id,
        title=title,
        session_id=session_id,
    )
    return {"ok": True, "thread": _serialize_thread(thread)}


@router.get("/api/threads/{thread_id}")
async def get_thread_route(thread_id: str, request: Request) -> dict[str, Any]:
    account_id, user_id, _ = _identity(request)
    try:
        thread = _thread_store().get_thread(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread_id,
        )
        messages = _thread_store().list_messages(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread_id,
        )
    except Exception as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    return {
        "thread": _serialize_thread(thread),
        "messages": [_serialize_message(m) for m in messages],
    }


@router.delete("/api/threads/{thread_id}")
async def delete_thread_route(thread_id: str, request: Request) -> dict[str, Any]:
    account_id, user_id, _ = _identity(request)
    try:
        thread = _thread_store().soft_delete_thread(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread_id,
        )
    except Exception as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    return {"ok": True, "thread": _serialize_thread(thread)}


@router.patch("/api/threads/{thread_id}")
async def rename_thread_route(
    thread_id: str,
    request: Request,
    body: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    account_id, user_id, _ = _identity(request)
    title = str(body.get("title") or "")
    try:
        thread = _thread_store().rename_thread(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread_id,
            title=title,
        )
    except Exception as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    return {"ok": True, "thread": _serialize_thread(thread)}


@router.post("/api/threads/{thread_id}/clear")
async def clear_thread_route(thread_id: str, request: Request) -> dict[str, Any]:
    """Drop every message in this thread but keep the thread row.

    Used by the sidebar "清除历史记录" menu action — title resets to
    "新对话" so the next user message can auto-rename, and the
    session_id stays so any file uploads remain reachable. Any derived
    context checkpoint is dropped too so the next /api/submit doesn't
    inject a summary that points at gone message_ids.
    """
    account_id, user_id, _ = _identity(request)
    try:
        removed = _thread_store().clear_messages(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread_id,
        )
    except Exception as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    return {"ok": True, "thread_id": thread_id, "cleared": removed}


@router.post("/api/threads/{thread_id}/compact")
async def compact_thread_route(thread_id: str, request: Request) -> dict[str, Any]:
    """Explicit `/compact` for the current thread.

    Always re-checks identity + session against the persisted thread row
    via SessionContextManager. Returns 200 + `compacted=false` when the
    history fits inside the recent-message window — that's not an error,
    the operation simply had nothing to do. Returns 200 + `compacted=true`
    when a new checkpoint was minted.

    The default NoopSummarizer returns an empty summary, in which case
    the manager refuses to persist a checkpoint and the response is
    `compacted=false` with `reason=summarizer_returned_empty`. Wire an
    LLM-backed summarizer via `_set_session_summarizer(...)` to actually
    compress."""
    from console_threads import ThreadAccessDenied, ThreadNotFound
    from session_context import SessionMismatch

    account_id, user_id, session_id = _identity(request)
    try:
        ckpt = await _session_context_manager().compact_session(
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            thread_id=thread_id,
            force=True,
        )
    except SessionMismatch as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except ThreadAccessDenied as exc:
        raise HTTPException(403, detail=str(exc)) from exc
    except ThreadNotFound as exc:
        raise HTTPException(404, detail=str(exc)) from exc

    if ckpt is None or not (ckpt.summary_text or "").strip():
        # Either nothing to compact, or the configured summarizer
        # returned empty. We surface a stable response shape so the SPA
        # doesn't have to guess.
        return {
            "ok": True,
            "compacted": False,
            "context": {
                "session_id": session_id,
                "thread_id": thread_id,
                "checkpoint_id": ckpt.checkpoint_id if ckpt else "",
                "reason": "no_summary_produced" if ckpt is None else "summarizer_returned_empty",
            },
        }
    return {
        "ok": True,
        "compacted": True,
        "context": {
            "session_id": session_id,
            "thread_id": thread_id,
            "checkpoint_id": ckpt.checkpoint_id,
            "up_to_message_id": ckpt.up_to_message_id,
            "approx_tokens": ckpt.approx_tokens,
            "policy_version": ckpt.policy_version,
            "covered_facts": len(ckpt.retained_facts),
            "covered_citations": len(ckpt.citations),
            "covered_open_tasks": len(ckpt.open_tasks),
        },
    }


@router.post("/api/threads/{thread_id}/messages")
async def append_message_route(
    thread_id: str,
    request: Request,
    body: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    account_id, user_id, session_id = _identity(request)
    role = str(body.get("role") or "user")
    content = str(body.get("content") or "")
    citations = body.get("citations") or []
    metadata = body.get("metadata") or {}
    if not isinstance(citations, list):
        citations = []
    if not isinstance(metadata, dict):
        metadata = {}
    # 4-tuple isolation: the SPA's X-Session-Id MUST match the thread's
    # stored session_id. Without this, a client that switched threads
    # mid-request can silently persist a message to the wrong thread —
    # exactly the cross-session bleed bug. Returns 409 on mismatch, 403
    # on ACL denial, 404 on missing thread.
    _require_thread_in_session(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        thread_id=thread_id,
    )
    # Separate failure modes so the SPA can tell "your message couldn't be
    # saved, retry" (5xx) from "thread is gone" (404) from "you don't own
    # this thread" (403) — the old blanket 404 hid DB busy / serialization
    # errors as "thread missing" and made the persistence look silent.
    from console_threads import ThreadAccessDenied, ThreadNotFound

    try:
        message = _thread_store().append_message(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread_id,
            role=role,
            content=content,
            citations=citations,
            metadata=metadata,
        )
    except ThreadAccessDenied as exc:
        raise HTTPException(403, detail=str(exc)) from exc
    except ThreadNotFound as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("event=append_message.failed thread_id=%s", thread_id)
        raise HTTPException(500, detail=f"persist failed: {exc}") from exc
    return {"ok": True, "message": _serialize_message(message)}


@router.patch("/api/threads/{thread_id}/messages/{message_id}/feedback")
async def message_feedback_route(
    thread_id: str,
    message_id: str,
    request: Request,
    body: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    """Persist a 👍 / 👎 (and optional comment) on a single message.

    Empty rating clears the feedback. The store lives in the same isolation
    domain as the thread, so callers must own the thread to flip the bit.
    """
    account_id, user_id, _ = _identity(request)
    rating = str(body.get("rating") or "")
    comment = str(body.get("comment") or "")
    try:
        message = _thread_store().set_message_feedback(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread_id,
            message_id=message_id,
            rating=rating,
            comment=comment,
        )
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    return {"ok": True, "message": _serialize_message(message)}


@router.post("/api/threads/{thread_id}/share")
async def share_thread_route(thread_id: str, request: Request) -> dict[str, Any]:
    """Mint a read-only snapshot token for the current thread.

    The snapshot is frozen — later edits to the thread don't bleed into the
    share. The viewer URL is generated via url_for so it works under both
    the standalone console (`/share/{token}`) and the driver-mounted one
    (`/console/share/{token}`).
    """
    account_id, user_id, _ = _identity(request)
    try:
        token, _snapshot = _thread_store().create_share_snapshot(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread_id,
        )
    except Exception as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    try:
        share_url = str(request.url_for("share_viewer", share_token=token))
    except Exception:
        # Fallback for environments where url_for isn't resolvable (e.g.
        # tests with a stripped-down ASGI app). Relative path still works.
        share_url = f"/share/{token}"
    return {"ok": True, "share_token": token, "share_url": share_url}


@router.get("/api/share/{share_token}")
async def get_share_route(share_token: str) -> dict[str, Any]:
    try:
        snapshot = _thread_store().get_share_snapshot(share_token=share_token)
    except Exception as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    return {"ok": True, "snapshot": snapshot}


@router.get("/share/{share_token}", response_class=HTMLResponse, name="share_viewer")
async def share_viewer(share_token: str, request: Request) -> HTMLResponse:
    """Serve a **standalone** read-only share page.

    This used to reuse the SPA via a `window.SHARED_TOKEN` injection into
    `index.html`, then hide most of the chrome with CSS. That still
    loaded the entire SPA — capability discovery, file list, thread
    sidebar, event stream — and made requests across the console API
    while only displaying the snapshot. It also leaked the rest of the
    console's surface to anyone with a share link.

    The new viewer is its own minimal HTML (`webui/share.html`) that
    talks to exactly ONE endpoint: `GET /api/share/{share_token}`. No
    app.js, no SPA boot, no identity inputs.
    """
    share_path = _WEBUI_DIR / "share.html"
    if not share_path.exists():
        raise HTTPException(404, detail="share viewer UI missing")
    raw_path = str(request.url.path)
    base = ""
    suffix = f"/share/{share_token}"
    if raw_path.endswith(suffix):
        base = raw_path[: -len(suffix)]
    body = (
        share_path.read_text(encoding="utf-8")
        .replace("__CONSOLE_BASE__", base)
        .replace("__ASSET_VERSION__", _asset_version())
        .replace("__SHARED_TOKEN__", share_token)
    )
    return HTMLResponse(body)


@router.get("/api/projects")
async def list_projects_route(request: Request) -> dict[str, Any]:
    account_id, _, _ = _identity(request)
    projects = _thread_store().list_projects(account_id=account_id)
    return {"projects": [_serialize_project(p) for p in projects]}


@router.post("/api/projects")
async def create_project_route(request: Request, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    account_id, _, _ = _identity(request)
    name = str(body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, detail="name required")
    project = _thread_store().create_project(
        account_id=account_id,
        name=name,
        description=str(body.get("description") or ""),
    )
    return {"ok": True, "project": _serialize_project(project)}


@router.get("/api/stream/task/{task_id}")
async def stream(task_id: str, request: Request):
    state = get_state()
    account_id, _, _ = _identity(request)

    async def gen():
        async for frame in stream_events(
            bus=state.progress_bus,
            account_id=account_id,
            task_id=task_id,
            heartbeat_seconds=10.0,
        ):
            yield frame

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
