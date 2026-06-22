"""Conversation thread + project store for the test console.

Scope choices (keep this small — not the prod chat persistence layer):
  * In-memory by default; durable via JSON snapshot when
    `CONSOLE_THREAD_STORE_PATH` is set.
  * `(account_id, user_id)` is the hard isolation key — same rules as
    FileMetadataStore.
  * Soft-delete only; no SCIM-style hard purge yet.
  * Projects are a thin grouping (id + name + capability allowlist) used
    for the left sidebar grouping; access checks beyond account/user are
    deferred to the H1 RBAC roadmap.

The store does NOT call LLM or any adapter — it just remembers what the
chat orchestrator (or any caller) appended.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    # Forward-only reference. `session_context` imports ThreadStore from
    # this module, so we cannot import it eagerly without a cycle. All
    # methods that traffic in `SessionContextCheckpoint` do a lazy import
    # inside the method body.
    from session_context import SessionContextCheckpoint


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class ChatProject:
    project_id: str
    account_id: str
    name: str
    description: str = ""
    capability_allowlist: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=_now)
    deleted: bool = False


@dataclass
class ChatMessage:
    message_id: str
    thread_id: str
    role: str  # "user" | "assistant" | "system"
    content: str
    citations: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=_now)


@dataclass
class ChatThread:
    thread_id: str
    account_id: str
    user_id: str
    project_id: str = ""
    title: str = "新对话"
    # Each thread owns its own session_id so file uploads / session_recent /
    # orchestrator state don't bleed across conversations. Defaults to the
    # thread_id at creation time; legacy threads loaded from snapshot get the
    # same fallback in _load.
    session_id: str = ""
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    last_message_at: str = field(default_factory=_now)
    deleted: bool = False


class ThreadStore(Protocol):
    def create_project(self, *, account_id: str, name: str, description: str = "") -> ChatProject: ...
    def list_projects(self, *, account_id: str) -> list[ChatProject]: ...

    def create_thread(
        self, *, account_id: str, user_id: str, project_id: str = "", title: str = "", session_id: str = ""
    ) -> ChatThread: ...
    def get_thread(self, *, account_id: str, user_id: str, thread_id: str) -> ChatThread: ...
    def list_threads(
        self, *, account_id: str, user_id: str, project_id: str = "", limit: int = 50
    ) -> list[ChatThread]: ...
    def soft_delete_thread(self, *, account_id: str, user_id: str, thread_id: str) -> ChatThread: ...
    def rename_thread(self, *, account_id: str, user_id: str, thread_id: str, title: str) -> ChatThread: ...

    def append_message(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
        role: str,
        content: str,
        citations: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ChatMessage: ...
    def list_messages(
        self, *, account_id: str, user_id: str, thread_id: str, limit: int = 200
    ) -> list[ChatMessage]: ...
    def clear_messages(self, *, account_id: str, user_id: str, thread_id: str) -> int: ...

    def set_message_feedback(
        self, *, account_id: str, user_id: str, thread_id: str, message_id: str, rating: str, comment: str = ""
    ) -> ChatMessage: ...

    def create_share_snapshot(self, *, account_id: str, user_id: str, thread_id: str) -> tuple[str, dict[str, Any]]: ...
    def get_share_snapshot(self, *, share_token: str) -> dict[str, Any]: ...

    # ---- session context checkpoints (derived compaction layer) -----
    # The actual SessionContextCheckpoint dataclass lives in
    # `session_context.py`; we use a forward string annotation here so
    # importing it eagerly doesn't create a cycle.
    def append_checkpoint(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        thread_id: str,
        checkpoint: "SessionContextCheckpoint",
    ) -> "SessionContextCheckpoint": ...

    def latest_checkpoint(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        thread_id: str,
    ) -> "SessionContextCheckpoint | None": ...

    def list_checkpoints(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        thread_id: str,
        limit: int = 20,
    ) -> list["SessionContextCheckpoint"]: ...

    def delete_checkpoints_for_thread(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
    ) -> int: ...


class ThreadNotFound(LookupError):
    pass


class ThreadAccessDenied(PermissionError):
    pass


@dataclass
class InMemoryThreadStore:
    """Process-local store. Optionally persists to a JSON file so a console
    restart doesn't wipe history — `CONSOLE_THREAD_STORE_PATH` env points
    at the file; absent → memory only.
    """

    snapshot_path: str | None = None
    _projects: dict[str, ChatProject] = field(default_factory=dict)
    _threads: dict[str, ChatThread] = field(default_factory=dict)
    _messages: dict[str, list[ChatMessage]] = field(default_factory=dict)
    # Share snapshots are frozen copies of a thread + its messages keyed by
    # an opaque token. Lookup is by-token only (no identity check) — the
    # token IS the capability. Snapshot strips owner identity fields so a
    # leaked link doesn't reveal account/user ids.
    _shares: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Session-context checkpoints (derived compaction layer) keyed by
    # thread_id. Stored as plain dicts so the snapshot save/load path
    # never has to import `session_context` — the per-thread dataclass is
    # rebuilt on read.
    _checkpoints: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        if self.snapshot_path:
            self._load()

    # ---- helpers ----------------------------------------------------------

    def _check(self, owner_account: str, owner_user: str, account_id: str, user_id: str) -> None:
        if owner_account != account_id or owner_user != user_id:
            raise ThreadAccessDenied("thread not accessible to this identity")

    def _save(self) -> None:
        if not self.snapshot_path:
            return
        path = Path(self.snapshot_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "projects": [asdict(p) for p in self._projects.values()],
            "threads": [asdict(t) for t in self._threads.values()],
            "messages": {tid: [asdict(m) for m in msgs] for tid, msgs in self._messages.items()},
            "shares": dict(self._shares),
            "checkpoints": {tid: list(rows) for tid, rows in self._checkpoints.items()},
        }
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def _load(self) -> None:
        path = Path(self.snapshot_path or "")
        if not path.exists():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return
        for p in payload.get("projects", []):
            project = ChatProject(**p)
            self._projects[project.project_id] = project
        for t in payload.get("threads", []):
            thread = ChatThread(**t)
            # Legacy snapshots (pre-per-thread session) leave session_id empty.
            # Fall back to thread_id so old threads keep working without
            # bleeding into the global "default-session" namespace.
            if not thread.session_id:
                thread.session_id = thread.thread_id
            self._threads[thread.thread_id] = thread
        for tid, items in (payload.get("messages") or {}).items():
            self._messages[tid] = [ChatMessage(**m) for m in items]
        for token, snapshot in (payload.get("shares") or {}).items():
            if isinstance(snapshot, dict):
                self._shares[token] = snapshot
        for tid, rows in (payload.get("checkpoints") or {}).items():
            if isinstance(rows, list):
                self._checkpoints[tid] = [dict(r) for r in rows if isinstance(r, dict)]

    # ---- projects ---------------------------------------------------------

    def create_project(self, *, account_id: str, name: str, description: str = "") -> ChatProject:
        with self._lock:
            project = ChatProject(
                project_id=uuid.uuid4().hex,
                account_id=account_id,
                name=name.strip() or "未命名项目",
                description=description.strip(),
            )
            self._projects[project.project_id] = project
            self._save()
            return project

    def list_projects(self, *, account_id: str) -> list[ChatProject]:
        with self._lock:
            return sorted(
                (p for p in self._projects.values() if p.account_id == account_id and not p.deleted),
                key=lambda p: p.created_at,
                reverse=True,
            )

    # ---- threads ----------------------------------------------------------

    def create_thread(
        self,
        *,
        account_id: str,
        user_id: str,
        project_id: str = "",
        title: str = "",
        session_id: str = "",
    ) -> ChatThread:
        with self._lock:
            thread_id = uuid.uuid4().hex
            thread = ChatThread(
                thread_id=thread_id,
                account_id=account_id,
                user_id=user_id,
                project_id=project_id,
                title=title.strip() or "新对话",
                session_id=(session_id.strip() or thread_id),
            )
            self._threads[thread.thread_id] = thread
            self._messages[thread.thread_id] = []
            self._save()
            return thread

    def get_thread(self, *, account_id: str, user_id: str, thread_id: str) -> ChatThread:
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.deleted:
                raise ThreadNotFound(f"thread {thread_id} not found")
            self._check(thread.account_id, thread.user_id, account_id, user_id)
            return thread

    def list_threads(
        self,
        *,
        account_id: str,
        user_id: str,
        project_id: str = "",
        limit: int = 50,
    ) -> list[ChatThread]:
        with self._lock:
            results = [
                t
                for t in self._threads.values()
                if not t.deleted
                and t.account_id == account_id
                and t.user_id == user_id
                and (not project_id or t.project_id == project_id)
            ]
            results.sort(key=lambda t: t.last_message_at, reverse=True)
            return results[:limit]

    def soft_delete_thread(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
    ) -> ChatThread:
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None:
                raise ThreadNotFound(f"thread {thread_id} not found")
            self._check(thread.account_id, thread.user_id, account_id, user_id)
            thread.deleted = True
            thread.updated_at = _now()
            # Stale checkpoints must not survive a soft-delete — otherwise
            # they could keep being injected as system messages on a
            # thread the user thinks they've thrown away.
            self._checkpoints.pop(thread_id, None)
            self._save()
            return thread

    def rename_thread(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
        title: str,
    ) -> ChatThread:
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.deleted:
                raise ThreadNotFound(f"thread {thread_id} not found")
            self._check(thread.account_id, thread.user_id, account_id, user_id)
            thread.title = title.strip() or thread.title
            thread.updated_at = _now()
            self._save()
            return thread

    # ---- messages ---------------------------------------------------------

    def append_message(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
        role: str,
        content: str,
        citations: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ChatMessage:
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.deleted:
                raise ThreadNotFound(f"thread {thread_id} not found")
            self._check(thread.account_id, thread.user_id, account_id, user_id)
            message = ChatMessage(
                message_id=uuid.uuid4().hex,
                thread_id=thread_id,
                role=role,
                content=content,
                citations=list(citations or []),
                metadata=dict(metadata or {}),
            )
            self._messages.setdefault(thread_id, []).append(message)
            # Auto-title from the first user message so the sidebar doesn't
            # remain a wall of "新对话" — Gemini and ChatGPT do the same.
            if role == "user" and thread.title == "新对话" and content.strip():
                thread.title = content.strip()[:40]
            thread.last_message_at = message.created_at
            thread.updated_at = message.created_at
            self._save()
            return message

    def list_messages(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
        limit: int = 200,
    ) -> list[ChatMessage]:
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.deleted:
                raise ThreadNotFound(f"thread {thread_id} not found")
            self._check(thread.account_id, thread.user_id, account_id, user_id)
            return list(self._messages.get(thread_id, []))[:limit]

    def clear_messages(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
    ) -> int:
        """Drop every message in a thread while keeping the thread row.

        Used by the sidebar "清除历史记录" action — the conversation stays
        in the sidebar and retains its session_id / title, but the
        message log is wiped. Title revert to "新对话" so the auto-rename
        from the next user message kicks in again.
        """
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.deleted:
                raise ThreadNotFound(f"thread {thread_id} not found")
            self._check(thread.account_id, thread.user_id, account_id, user_id)
            removed = len(self._messages.get(thread_id, []))
            self._messages[thread_id] = []
            # Drop any checkpoint built from the now-deleted history —
            # carrying a summary that points at gone message_ids would
            # confuse `SessionContextManager._messages_after`.
            self._checkpoints.pop(thread_id, None)
            thread.title = "新对话"
            thread.updated_at = _now()
            self._save()
            return removed

    # ---- feedback ---------------------------------------------------------

    _ALLOWED_FEEDBACK_RATINGS = {"up", "down", ""}

    def set_message_feedback(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
        message_id: str,
        rating: str,
        comment: str = "",
    ) -> ChatMessage:
        rating = (rating or "").strip().lower()
        if rating not in self._ALLOWED_FEEDBACK_RATINGS:
            raise ValueError(f"invalid feedback rating: {rating!r}")
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.deleted:
                raise ThreadNotFound(f"thread {thread_id} not found")
            self._check(thread.account_id, thread.user_id, account_id, user_id)
            for msg in self._messages.get(thread_id, []):
                if msg.message_id != message_id:
                    continue
                if rating:
                    msg.metadata["feedback"] = {
                        "rating": rating,
                        "comment": comment.strip(),
                        "updated_at": _now(),
                    }
                else:
                    msg.metadata.pop("feedback", None)
                thread.updated_at = _now()
                self._save()
                return msg
            raise ThreadNotFound(f"message {message_id} not found in thread {thread_id}")

    # ---- share snapshots --------------------------------------------------

    def create_share_snapshot(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
    ) -> tuple[str, dict[str, Any]]:
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.deleted:
                raise ThreadNotFound(f"thread {thread_id} not found")
            self._check(thread.account_id, thread.user_id, account_id, user_id)
            messages = list(self._messages.get(thread_id, []))
            snapshot: dict[str, Any] = {
                "share_token": uuid.uuid4().hex,
                "created_at": _now(),
                "thread": {
                    # No account_id / user_id — the token is the capability,
                    # don't bleed identity if it leaks.
                    "thread_id": thread.thread_id,
                    "title": thread.title,
                    "project_id": thread.project_id,
                    "created_at": thread.created_at,
                    "updated_at": thread.updated_at,
                    "last_message_at": thread.last_message_at,
                },
                "messages": [
                    {
                        "message_id": m.message_id,
                        "role": m.role,
                        "content": m.content,
                        "citations": list(m.citations),
                        "metadata": dict(m.metadata),
                        "created_at": m.created_at,
                    }
                    for m in messages
                ],
            }
            self._shares[snapshot["share_token"]] = snapshot
            self._save()
            return snapshot["share_token"], snapshot

    def get_share_snapshot(self, *, share_token: str) -> dict[str, Any]:
        with self._lock:
            snapshot = self._shares.get(share_token)
            if snapshot is None:
                raise ThreadNotFound(f"share {share_token} not found")
            # Return a deep-enough copy so callers can't mutate stored state.
            return {
                "share_token": snapshot.get("share_token"),
                "created_at": snapshot.get("created_at"),
                "thread": dict(snapshot.get("thread") or {}),
                "messages": [dict(m) for m in (snapshot.get("messages") or [])],
            }

    # ---- session-context checkpoints -------------------------------------

    def _checkpoint_from_row(self, row: dict[str, Any]) -> "SessionContextCheckpoint":
        # Lazy import to break the session_context ↔ console_threads cycle.
        from session_context import SessionContextCheckpoint

        return SessionContextCheckpoint(
            checkpoint_id=row["checkpoint_id"],
            account_id=row["account_id"],
            user_id=row["user_id"],
            session_id=row["session_id"],
            thread_id=row["thread_id"],
            up_to_message_id=row["up_to_message_id"],
            summary_text=row.get("summary_text") or "",
            retained_facts=list(row.get("retained_facts") or []),
            citations=list(row.get("citations") or []),
            open_tasks=list(row.get("open_tasks") or []),
            approx_tokens=int(row.get("approx_tokens") or 0),
            policy_version=row.get("policy_version") or "",
            created_at=row.get("created_at") or _now(),
        )

    def append_checkpoint(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        thread_id: str,
        checkpoint: "SessionContextCheckpoint",
    ) -> "SessionContextCheckpoint":
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.deleted:
                raise ThreadNotFound(f"thread {thread_id} not found")
            self._check(thread.account_id, thread.user_id, account_id, user_id)
            # Reject scope mismatches: checkpoint must agree with both the
            # caller identity AND the thread's persisted session.
            if (
                checkpoint.account_id != account_id
                or checkpoint.user_id != user_id
                or checkpoint.session_id != session_id
                or checkpoint.thread_id != thread_id
                or (thread.session_id and thread.session_id != session_id)
            ):
                raise ThreadAccessDenied("checkpoint scope mismatch (account/user/session/thread)")
            row = {
                "checkpoint_id": checkpoint.checkpoint_id,
                "account_id": checkpoint.account_id,
                "user_id": checkpoint.user_id,
                "session_id": checkpoint.session_id,
                "thread_id": checkpoint.thread_id,
                "up_to_message_id": checkpoint.up_to_message_id,
                "summary_text": checkpoint.summary_text,
                "retained_facts": list(checkpoint.retained_facts or []),
                "citations": list(checkpoint.citations or []),
                "open_tasks": list(checkpoint.open_tasks or []),
                "approx_tokens": int(checkpoint.approx_tokens or 0),
                "policy_version": checkpoint.policy_version,
                "created_at": checkpoint.created_at,
            }
            self._checkpoints.setdefault(thread_id, []).append(row)
            self._save()
            return self._checkpoint_from_row(row)

    def latest_checkpoint(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        thread_id: str,
    ) -> "SessionContextCheckpoint | None":
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.deleted:
                raise ThreadNotFound(f"thread {thread_id} not found")
            self._check(thread.account_id, thread.user_id, account_id, user_id)
            if thread.session_id and thread.session_id != session_id:
                return None
            rows = self._checkpoints.get(thread_id) or []
            scoped = [
                r
                for r in rows
                if r.get("account_id") == account_id
                and r.get("user_id") == user_id
                and r.get("session_id") == session_id
            ]
            if not scoped:
                return None
            scoped.sort(key=lambda r: r.get("created_at") or "")
            return self._checkpoint_from_row(scoped[-1])

    def list_checkpoints(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        thread_id: str,
        limit: int = 20,
    ) -> list["SessionContextCheckpoint"]:
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.deleted:
                raise ThreadNotFound(f"thread {thread_id} not found")
            self._check(thread.account_id, thread.user_id, account_id, user_id)
            rows = self._checkpoints.get(thread_id) or []
            scoped = [
                r
                for r in rows
                if r.get("account_id") == account_id
                and r.get("user_id") == user_id
                and r.get("session_id") == session_id
            ]
            scoped.sort(key=lambda r: r.get("created_at") or "", reverse=True)
            return [self._checkpoint_from_row(r) for r in scoped[:limit]]

    def delete_checkpoints_for_thread(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
    ) -> int:
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None:
                # Allow no-op delete on already-gone threads — caller may
                # be racing with soft_delete; better than raising.
                return 0
            self._check(thread.account_id, thread.user_id, account_id, user_id)
            removed = len(self._checkpoints.get(thread_id) or [])
            self._checkpoints.pop(thread_id, None)
            if removed:
                self._save()
            return removed


# ---------------------------------------------------------------------------
# SQLite-backed implementation
# ---------------------------------------------------------------------------


def _default_sqlite_path() -> str:
    """Console-specific default DB path.

    Kept separate from the product LocalSQLiteStore default (`SUPERVISOR_
    LOCAL_DB_PATH`) so a developer running both at once doesn't end up with
    accidental cross-pollination. Override with `CONSOLE_SQLITE_DB_PATH`.
    """
    override = (os.getenv("CONSOLE_SQLITE_DB_PATH") or "").strip()
    if override:
        return override
    home = Path(os.path.expanduser("~"))
    return str(home / ".arkclaw" / "console_threads.db")


class SqliteThreadStore:
    """SQLite-backed ThreadStore.

    Uses the product migration set (`storage/sqlite_store.py`) so the
    console DB starts with the same tenant/user/capability tables as the
    real backend, plus the chat_* tables added in migration 0002. The
    implementation mirrors `InMemoryThreadStore` semantically — tests can
    swap one for the other behind the `ThreadStore` Protocol.
    """

    _ALLOWED_FEEDBACK_RATINGS = {"up", "down", ""}

    def __init__(self, db_path: str | None = None) -> None:
        # Late import to keep storage/* a private dependency surface for
        # this module — avoids a circular import if storage ever grows a
        # console-aware helper.
        from storage.sqlite_store import LocalSQLiteStore

        self.db_path = (db_path or _default_sqlite_path()).strip()
        self._local = LocalSQLiteStore(self.db_path)
        # Schema bootstrap is idempotent; safe to call on every process start.
        self._local.apply_migrations()
        self._lock = threading.Lock()

    # ---- helpers ----------------------------------------------------------

    @contextlib.contextmanager
    def _open(self):
        """Open a connection for a single transaction.

        `with conn:` only commits/rolls back; it does NOT close the
        connection. Without explicit closing we leak file descriptors and
        — worse on SQLite — keep multiple readers around long enough that
        WAL/journal cleanup is delayed. Wrap the connection so commit and
        close both run on exit. Also raise busy_timeout so a concurrent
        writer (send + auto-persist) waits instead of failing with
        "database is locked".
        """
        conn = self._local.connect()
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _row_to_thread(row: sqlite3.Row) -> ChatThread:
        return ChatThread(
            thread_id=row["thread_id"],
            account_id=row["account_id"],
            user_id=row["user_id"],
            project_id=row["project_id"] or "",
            title=row["title"] or "新对话",
            session_id=row["session_id"] or row["thread_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            last_message_at=row["last_message_at"],
            deleted=bool(row["deleted"]),
        )

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> ChatMessage:
        return ChatMessage(
            message_id=row["message_id"],
            thread_id=row["thread_id"],
            role=row["role"],
            content=row["content"] or "",
            citations=json.loads(row["citations_json"] or "[]"),
            metadata=json.loads(row["metadata_json"] or "{}"),
            created_at=row["created_at"],
        )

    @staticmethod
    def _row_to_project(row: sqlite3.Row) -> ChatProject:
        return ChatProject(
            project_id=row["project_id"],
            account_id=row["account_id"],
            name=row["name"] or "未命名项目",
            description=row["description"] or "",
            capability_allowlist=json.loads(row["capability_allowlist_json"] or "[]"),
            created_at=row["created_at"],
            deleted=bool(row["deleted"]),
        )

    def _require_thread(
        self,
        conn: sqlite3.Connection,
        thread_id: str,
        account_id: str,
        user_id: str,
    ) -> ChatThread:
        row = conn.execute(
            "SELECT * FROM chat_threads WHERE thread_id = ? AND deleted = 0",
            (thread_id,),
        ).fetchone()
        if row is None:
            raise ThreadNotFound(f"thread {thread_id} not found")
        thread = self._row_to_thread(row)
        if thread.account_id != account_id or thread.user_id != user_id:
            raise ThreadAccessDenied("thread not accessible to this identity")
        return thread

    # ---- projects ---------------------------------------------------------

    def create_project(self, *, account_id: str, name: str, description: str = "") -> ChatProject:
        project = ChatProject(
            project_id=uuid.uuid4().hex,
            account_id=account_id,
            name=name.strip() or "未命名项目",
            description=description.strip(),
        )
        with self._lock, self._open() as conn:
            conn.execute(
                """
                INSERT INTO chat_projects(
                  project_id, account_id, name, description,
                  capability_allowlist_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    project.project_id,
                    project.account_id,
                    project.name,
                    project.description,
                    json.dumps(project.capability_allowlist, ensure_ascii=False),
                    project.created_at,
                ),
            )
        return project

    def list_projects(self, *, account_id: str) -> list[ChatProject]:
        with self._lock, self._open() as conn:
            rows = conn.execute(
                """
                SELECT * FROM chat_projects
                WHERE account_id = ? AND deleted = 0
                ORDER BY created_at DESC
                """,
                (account_id,),
            ).fetchall()
        return [self._row_to_project(r) for r in rows]

    # ---- threads ----------------------------------------------------------

    def create_thread(
        self,
        *,
        account_id: str,
        user_id: str,
        project_id: str = "",
        title: str = "",
        session_id: str = "",
    ) -> ChatThread:
        thread_id = uuid.uuid4().hex
        thread = ChatThread(
            thread_id=thread_id,
            account_id=account_id,
            user_id=user_id,
            project_id=project_id,
            title=title.strip() or "新对话",
            session_id=(session_id.strip() or thread_id),
        )
        with self._lock, self._open() as conn:
            conn.execute(
                """
                INSERT INTO chat_threads(
                  thread_id, account_id, user_id, project_id, title,
                  session_id, created_at, updated_at, last_message_at, deleted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    thread.thread_id,
                    thread.account_id,
                    thread.user_id,
                    thread.project_id,
                    thread.title,
                    thread.session_id,
                    thread.created_at,
                    thread.updated_at,
                    thread.last_message_at,
                ),
            )
        return thread

    def get_thread(self, *, account_id: str, user_id: str, thread_id: str) -> ChatThread:
        with self._lock, self._open() as conn:
            return self._require_thread(conn, thread_id, account_id, user_id)

    def list_threads(
        self,
        *,
        account_id: str,
        user_id: str,
        project_id: str = "",
        limit: int = 50,
    ) -> list[ChatThread]:
        with self._lock, self._open() as conn:
            if project_id:
                rows = conn.execute(
                    """
                    SELECT * FROM chat_threads
                    WHERE account_id = ? AND user_id = ? AND deleted = 0
                      AND project_id = ?
                    ORDER BY last_message_at DESC
                    LIMIT ?
                    """,
                    (account_id, user_id, project_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM chat_threads
                    WHERE account_id = ? AND user_id = ? AND deleted = 0
                    ORDER BY last_message_at DESC
                    LIMIT ?
                    """,
                    (account_id, user_id, limit),
                ).fetchall()
        return [self._row_to_thread(r) for r in rows]

    def soft_delete_thread(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
    ) -> ChatThread:
        now = _now()
        with self._lock, self._open() as conn:
            thread = self._require_thread(conn, thread_id, account_id, user_id)
            conn.execute(
                "UPDATE chat_threads SET deleted = 1, updated_at = ? WHERE thread_id = ?",
                (now, thread_id),
            )
            # Drop derived checkpoints — see InMemoryThreadStore for why
            # we don't keep stale summaries pointing at a soft-deleted
            # thread.
            conn.execute(
                """
                DELETE FROM session_context_checkpoints
                WHERE account_id = ? AND user_id = ? AND thread_id = ?
                """,
                (account_id, user_id, thread_id),
            )
            thread.deleted = True
            thread.updated_at = now
            return thread

    def rename_thread(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
        title: str,
    ) -> ChatThread:
        now = _now()
        with self._lock, self._open() as conn:
            thread = self._require_thread(conn, thread_id, account_id, user_id)
            new_title = title.strip() or thread.title
            conn.execute(
                "UPDATE chat_threads SET title = ?, updated_at = ? WHERE thread_id = ?",
                (new_title, now, thread_id),
            )
            thread.title = new_title
            thread.updated_at = now
            return thread

    # ---- messages ---------------------------------------------------------

    def append_message(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
        role: str,
        content: str,
        citations: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ChatMessage:
        message = ChatMessage(
            message_id=uuid.uuid4().hex,
            thread_id=thread_id,
            role=role,
            content=content,
            citations=list(citations or []),
            metadata=dict(metadata or {}),
        )
        with self._lock, self._open() as conn:
            thread = self._require_thread(conn, thread_id, account_id, user_id)
            conn.execute(
                """
                INSERT INTO chat_messages(
                  message_id, thread_id, role, content,
                  citations_json, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message.message_id,
                    message.thread_id,
                    message.role,
                    message.content,
                    json.dumps(message.citations, ensure_ascii=False),
                    json.dumps(message.metadata, ensure_ascii=False),
                    message.created_at,
                ),
            )
            # Auto-title from the first user message — same UX as ChatGPT /
            # Gemini so the sidebar doesn't stay a wall of "新对话".
            if role == "user" and thread.title == "新对话" and content.strip():
                new_title = content.strip()[:40]
                conn.execute(
                    "UPDATE chat_threads SET title = ?, last_message_at = ?, updated_at = ? WHERE thread_id = ?",
                    (new_title, message.created_at, message.created_at, thread_id),
                )
            else:
                conn.execute(
                    "UPDATE chat_threads SET last_message_at = ?, updated_at = ? WHERE thread_id = ?",
                    (message.created_at, message.created_at, thread_id),
                )
        return message

    def list_messages(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
        limit: int = 200,
    ) -> list[ChatMessage]:
        with self._lock, self._open() as conn:
            self._require_thread(conn, thread_id, account_id, user_id)
            # message_id tiebreaker so two messages sharing a created_at
            # (user + assistant of one turn appended in quick succession,
            # or two tabs writing in the same microsecond) come back in a
            # deterministic order on every reload.
            rows = conn.execute(
                """
                SELECT * FROM chat_messages
                WHERE thread_id = ?
                ORDER BY created_at ASC, message_id ASC
                LIMIT ?
                """,
                (thread_id, limit),
            ).fetchall()
        return [self._row_to_message(r) for r in rows]

    def clear_messages(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
    ) -> int:
        now = _now()
        with self._lock, self._open() as conn:
            self._require_thread(conn, thread_id, account_id, user_id)
            cursor = conn.execute(
                "DELETE FROM chat_messages WHERE thread_id = ?",
                (thread_id,),
            )
            removed = cursor.rowcount or 0
            # Reset title so the next user message can auto-rename the
            # thread (mirrors the in-memory behaviour).
            conn.execute(
                "UPDATE chat_threads SET title = '新对话', updated_at = ? WHERE thread_id = ?",
                (now, thread_id),
            )
            # Stale checkpoints reference message_ids that no longer
            # exist; drop them so the next /api/submit doesn't try to
            # treat them as anchors.
            conn.execute(
                """
                DELETE FROM session_context_checkpoints
                WHERE account_id = ? AND user_id = ? AND thread_id = ?
                """,
                (account_id, user_id, thread_id),
            )
        return removed

    # ---- feedback ---------------------------------------------------------

    def set_message_feedback(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
        message_id: str,
        rating: str,
        comment: str = "",
    ) -> ChatMessage:
        rating = (rating or "").strip().lower()
        if rating not in self._ALLOWED_FEEDBACK_RATINGS:
            raise ValueError(f"invalid feedback rating: {rating!r}")
        with self._lock, self._open() as conn:
            self._require_thread(conn, thread_id, account_id, user_id)
            row = conn.execute(
                "SELECT * FROM chat_messages WHERE message_id = ? AND thread_id = ?",
                (message_id, thread_id),
            ).fetchone()
            if row is None:
                raise ThreadNotFound(f"message {message_id} not found in thread {thread_id}")
            metadata = json.loads(row["metadata_json"] or "{}")
            if rating:
                metadata["feedback"] = {
                    "rating": rating,
                    "comment": comment.strip(),
                    "updated_at": _now(),
                }
            else:
                metadata.pop("feedback", None)
            now = _now()
            conn.execute(
                "UPDATE chat_messages SET metadata_json = ? WHERE message_id = ?",
                (json.dumps(metadata, ensure_ascii=False), message_id),
            )
            conn.execute(
                "UPDATE chat_threads SET updated_at = ? WHERE thread_id = ?",
                (now, thread_id),
            )
            updated = conn.execute(
                "SELECT * FROM chat_messages WHERE message_id = ?",
                (message_id,),
            ).fetchone()
        return self._row_to_message(updated)

    # ---- share snapshots --------------------------------------------------

    def create_share_snapshot(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
    ) -> tuple[str, dict[str, Any]]:
        with self._lock, self._open() as conn:
            thread = self._require_thread(conn, thread_id, account_id, user_id)
            rows = conn.execute(
                """
                SELECT * FROM chat_messages
                WHERE thread_id = ?
                ORDER BY created_at ASC, message_id ASC
                """,
                (thread_id,),
            ).fetchall()
            snapshot: dict[str, Any] = {
                "share_token": uuid.uuid4().hex,
                "created_at": _now(),
                "thread": {
                    "thread_id": thread.thread_id,
                    "title": thread.title,
                    "project_id": thread.project_id,
                    "created_at": thread.created_at,
                    "updated_at": thread.updated_at,
                    "last_message_at": thread.last_message_at,
                },
                "messages": [
                    {
                        "message_id": r["message_id"],
                        "role": r["role"],
                        "content": r["content"] or "",
                        "citations": json.loads(r["citations_json"] or "[]"),
                        "metadata": json.loads(r["metadata_json"] or "{}"),
                        "created_at": r["created_at"],
                    }
                    for r in rows
                ],
            }
            conn.execute(
                "INSERT INTO chat_shares(share_token, snapshot_json, created_at) VALUES (?, ?, ?)",
                (snapshot["share_token"], json.dumps(snapshot, ensure_ascii=False), snapshot["created_at"]),
            )
        return snapshot["share_token"], snapshot

    def get_share_snapshot(self, *, share_token: str) -> dict[str, Any]:
        with self._lock, self._open() as conn:
            row = conn.execute(
                "SELECT snapshot_json FROM chat_shares WHERE share_token = ?",
                (share_token,),
            ).fetchone()
        if row is None:
            raise ThreadNotFound(f"share {share_token} not found")
        return json.loads(row["snapshot_json"])

    # ---- session-context checkpoints -------------------------------------

    def _row_to_checkpoint(self, row: sqlite3.Row) -> "SessionContextCheckpoint":
        from session_context import SessionContextCheckpoint

        return SessionContextCheckpoint(
            checkpoint_id=row["checkpoint_id"],
            account_id=row["account_id"],
            user_id=row["user_id"],
            session_id=row["session_id"],
            thread_id=row["thread_id"] or "",
            up_to_message_id=row["up_to_message_id"] or "",
            summary_text=row["summary_text"] or "",
            retained_facts=json.loads(row["retained_facts_json"] or "[]"),
            citations=json.loads(row["citations_json"] or "[]"),
            open_tasks=json.loads(row["open_tasks_json"] or "[]"),
            approx_tokens=int(row["approx_tokens"] or 0),
            policy_version=row["policy_version"] or "",
            created_at=row["created_at"],
        )

    def append_checkpoint(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        thread_id: str,
        checkpoint: "SessionContextCheckpoint",
    ) -> "SessionContextCheckpoint":
        with self._lock, self._open() as conn:
            thread = self._require_thread(conn, thread_id, account_id, user_id)
            if (
                checkpoint.account_id != account_id
                or checkpoint.user_id != user_id
                or checkpoint.session_id != session_id
                or checkpoint.thread_id != thread_id
                or (thread.session_id and thread.session_id != session_id)
            ):
                raise ThreadAccessDenied("checkpoint scope mismatch (account/user/session/thread)")
            conn.execute(
                """
                INSERT INTO session_context_checkpoints(
                  checkpoint_id, account_id, user_id, session_id, thread_id,
                  up_to_message_id, summary_text,
                  retained_facts_json, citations_json, open_tasks_json,
                  approx_tokens, policy_version, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    checkpoint.checkpoint_id,
                    checkpoint.account_id,
                    checkpoint.user_id,
                    checkpoint.session_id,
                    checkpoint.thread_id,
                    checkpoint.up_to_message_id,
                    checkpoint.summary_text,
                    json.dumps(list(checkpoint.retained_facts or []), ensure_ascii=False),
                    json.dumps(list(checkpoint.citations or []), ensure_ascii=False),
                    json.dumps(list(checkpoint.open_tasks or []), ensure_ascii=False),
                    int(checkpoint.approx_tokens or 0),
                    checkpoint.policy_version,
                    checkpoint.created_at,
                ),
            )
        return checkpoint

    def latest_checkpoint(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        thread_id: str,
    ) -> "SessionContextCheckpoint | None":
        with self._lock, self._open() as conn:
            thread = self._require_thread(conn, thread_id, account_id, user_id)
            if thread.session_id and thread.session_id != session_id:
                # Don't surface checkpoints from another session even if
                # the caller happens to have written some.
                return None
            row = conn.execute(
                """
                SELECT * FROM session_context_checkpoints
                WHERE account_id = ? AND user_id = ? AND session_id = ?
                  AND thread_id = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (account_id, user_id, session_id, thread_id),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_checkpoint(row)

    def list_checkpoints(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        thread_id: str,
        limit: int = 20,
    ) -> list["SessionContextCheckpoint"]:
        with self._lock, self._open() as conn:
            self._require_thread(conn, thread_id, account_id, user_id)
            rows = conn.execute(
                """
                SELECT * FROM session_context_checkpoints
                WHERE account_id = ? AND user_id = ? AND session_id = ?
                  AND thread_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (account_id, user_id, session_id, thread_id, limit),
            ).fetchall()
        return [self._row_to_checkpoint(r) for r in rows]

    def delete_checkpoints_for_thread(
        self,
        *,
        account_id: str,
        user_id: str,
        thread_id: str,
    ) -> int:
        with self._lock, self._open() as conn:
            # Allow no-op when the thread is gone; we don't want to
            # raise on a race with soft_delete.
            row = conn.execute(
                "SELECT account_id, user_id FROM chat_threads WHERE thread_id = ?",
                (thread_id,),
            ).fetchone()
            if row is None:
                return 0
            if row["account_id"] != account_id or row["user_id"] != user_id:
                raise ThreadAccessDenied("thread not accessible to this identity")
            cursor = conn.execute(
                """
                DELETE FROM session_context_checkpoints
                WHERE account_id = ? AND user_id = ? AND thread_id = ?
                """,
                (account_id, user_id, thread_id),
            )
            return cursor.rowcount or 0


_STORE: ThreadStore | None = None


def get_thread_store() -> ThreadStore:
    """Resolve the active thread store.

    Resolution order:
      1. Already-initialized singleton (tests use `reset_thread_store` to
         swap it out).
      2. `CONSOLE_THREAD_STORE_BACKEND=memory` → in-memory dict (handy in
         tests where the disk I/O is noise).
      3. Default: SQLite at `~/.arkclaw/console_threads.db` (override via
         `CONSOLE_SQLITE_DB_PATH`). If anything in the SQLite bootstrap
         fails — read-only filesystem, missing migration, etc. — we fall
         back to the legacy in-memory + JSON-snapshot path so the console
         keeps running.
    """
    global _STORE
    if _STORE is not None:
        return _STORE
    backend = (os.getenv("CONSOLE_THREAD_STORE_BACKEND") or "").strip().lower()
    if backend == "memory":
        snapshot = (os.getenv("CONSOLE_THREAD_STORE_PATH") or "").strip()
        _STORE = InMemoryThreadStore(snapshot_path=snapshot or None)
        return _STORE
    try:
        _STORE = SqliteThreadStore()
    except Exception:
        snapshot = (os.getenv("CONSOLE_THREAD_STORE_PATH") or "").strip()
        _STORE = InMemoryThreadStore(snapshot_path=snapshot or None)
    return _STORE


def reset_thread_store() -> None:
    """Test helper. Also resets the console_routes session-context
    manager so it doesn't keep a reference to the now-stale store.
    """
    global _STORE
    _STORE = None
    try:
        import console_routes

        console_routes._reset_session_context_manager()
    except Exception:
        # console_routes may not be importable in some unit tests that
        # don't pull in FastAPI — best-effort only.
        pass


__all__ = [
    "ChatMessage",
    "ChatProject",
    "ChatThread",
    "InMemoryThreadStore",
    "SqliteThreadStore",
    "ThreadAccessDenied",
    "ThreadNotFound",
    "ThreadStore",
    "get_thread_store",
    "reset_thread_store",
]
