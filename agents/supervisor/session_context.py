"""Session-scoped chat context manager.

Bridges the persisted chat thread (`console_threads`) and the LLM
``messages`` array that ChatOrchestrator hands to a model.

Three responsibilities:

  1. **Multi-turn assembly.** Pull prior messages for one
     ``(account_id, user_id, session_id, thread_id)`` scope and append the
     current prompt as the trailing ``user`` turn. The console persists
     the user/assistant pair *after* `/api/submit` returns, so this
     module is the one that ensures the LLM sees the current input.

  2. **Tenant-scoped compaction.** When the running context exceeds the
     configured budget, fold older raw turns into a checkpoint
     (`SessionContextCheckpoint`) stored against the same four-tuple.
     Subsequent turns prepend the checkpoint as a single ``system``
     message + keep the most recent raw turns intact. Chat messages and
     ADK events are NEVER deleted by this module — checkpoints are an
     additive optimization layer.

  3. **Strict isolation.** Every read/write re-checks the full
     ``(account, user, session, thread)`` tuple against the thread row.
     A request that supplies a session header that disagrees with the
     thread's own ``session_id`` is refused, not silently routed.

The compaction step is delegated to a `Summarizer` protocol so tests can
inject a deterministic fake. The default `NoopSummarizer` is intentionally
inert — it returns an empty `SummaryResult`, and the manager refuses to
persist an empty checkpoint, so wiring `NoopSummarizer` keeps the runtime
honest: when no LLM-backed summarizer is configured the manager degrades
to truncation rather than pretending it compressed older history.
"""

from __future__ import annotations

import math
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

from console_threads import (
    ChatMessage,
    ThreadAccessDenied,
    ThreadStore,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Tokenization estimate (CJK-aware, no external deps)
# ---------------------------------------------------------------------------


def _is_cjk(ch: str) -> bool:
    """Return True for the bulk of CJK ideographs + kana ranges.

    Cheap range checks — good enough for an estimator. We don't need to
    nail every CJK supplementary plane character; the goal is to stop
    underestimating Chinese inputs by ~2x.
    """
    if not ch:
        return False
    code = ord(ch)
    return (
        0x3400 <= code <= 0x4DBF  # CJK Extension A
        or 0x4E00 <= code <= 0x9FFF  # CJK Unified Ideographs
        or 0xF900 <= code <= 0xFAFF  # CJK Compatibility Ideographs
        or 0x3040 <= code <= 0x30FF  # Hiragana + Katakana
        or 0xAC00 <= code <= 0xD7AF  # Hangul Syllables
    )


# Char-per-token ratios used by `approx_tokens`. ASCII / Latin scripts
# average ~4 chars per token under BPE; CJK averages closer to 1.8 chars
# per token because every ideograph typically owns its own token (or
# splits across two). The blended estimate lets one threshold (in tokens)
# behave sanely across both kinds of input. A real tokenizer is still on
# the Todo list — see `docs/implementation-status.md`.
_CJK_CHARS_PER_TOKEN = 1.8
_NON_CJK_CHARS_PER_TOKEN = 4.0


def approx_tokens(text: str | None) -> int:
    """CJK-aware char→token estimate.

    Counts CJK chars and non-CJK chars separately, then sums the two
    estimates. Returns at least 1 for any non-empty input so callers can
    treat 0 as "no content" and avoid div-by-zero in ratio math. Accepts
    ``None`` (returns 0) so callers don't need to guard before calling.
    """
    if not text:
        return 0
    cjk = 0
    other = 0
    for ch in text:
        if ch.isspace():
            other += 1
            continue
        if _is_cjk(ch):
            cjk += 1
        else:
            other += 1
    est = math.ceil(cjk / _CJK_CHARS_PER_TOKEN) + math.ceil(other / _NON_CJK_CHARS_PER_TOKEN)
    return max(1, est)


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class SessionContextError(Exception):
    """Base — distinguishable from ThreadNotFound/ThreadAccessDenied so
    routes can map us to a different HTTP status if they want."""


class SessionMismatch(SessionContextError):
    """Raised when the request's session header disagrees with the
    thread's stored session_id. Treated as 409 by the API layer — the
    client must reload the active thread instead of letting messages
    silently land in the wrong session bucket."""


# ---------------------------------------------------------------------------
# Public dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SessionContextPolicy:
    """Knobs for the compaction trigger + LLM-input budget.

    Everything is denominated in **tokens** (via `approx_tokens`) so a
    single threshold behaves the same for Chinese and English inputs.
    Trigger is an OR of two conditions, whichever fires first:

      * `current_tokens >= compact_trigger_tokens` — absolute cap that
        protects against runaway cost on huge windows.
      * `remaining_window <= window_tokens * compact_trigger_remaining_ratio`
        — relative cap that protects small-window models where 80K is
        never reached but the conversation has filled most of the window.

    `min_compactable_tokens` keeps the manager from wasting an LLM call
    on a tiny conversation (e.g. compressing 4K tokens to 1K saves
    nothing once the summarizer roundtrip is counted).

    `policy_version` is pinned onto every checkpoint so a future policy
    change can be detected at read time.
    """

    window_tokens: int = 200_000
    compact_trigger_tokens: int = 80_000
    compact_trigger_remaining_ratio: float = 0.30
    max_input_ratio: float = 0.80
    max_summary_tokens: int = 10_000
    recent_message_count: int = 24
    min_compactable_tokens: int = 8_000
    policy_version: str = "v2"
    enabled: bool = True

    @property
    def max_input_tokens(self) -> int:
        """How many tokens the assembled `messages` array may carry.

        Leaves the remaining `(1 - max_input_ratio)` of the window as
        output headroom — most providers count completion tokens against
        the same window as the prompt.
        """
        return max(1, int(self.window_tokens * self.max_input_ratio))

    def should_compact(self, *, current_tokens: int, history_tokens: int) -> bool:
        """OR-trigger evaluator.

        ``current_tokens`` is the assembled prompt (history + checkpoint
        + current user turn). ``history_tokens`` is the slice eligible
        for compaction — separate so we can skip compaction when history
        is too small to bother, regardless of how big the *current* slot
        is (a long current prompt + huge attachment doesn't justify
        burning the budget on summarizing two prior turns).
        """
        if not self.enabled:
            return False
        if history_tokens < self.min_compactable_tokens:
            return False
        if current_tokens >= self.compact_trigger_tokens:
            return True
        remaining = self.window_tokens - current_tokens
        return remaining <= self.window_tokens * self.compact_trigger_remaining_ratio

    @classmethod
    def from_env(cls) -> "SessionContextPolicy":
        def _int(name: str, default: int) -> int:
            raw = (os.getenv(name) or "").strip()
            if not raw:
                return default
            try:
                return max(0, int(raw))
            except ValueError:
                return default

        def _float(name: str, default: float) -> float:
            raw = (os.getenv(name) or "").strip()
            if not raw:
                return default
            try:
                val = float(raw)
            except ValueError:
                return default
            if val < 0:
                return 0.0
            if val > 1:
                return 1.0
            return val

        enabled_raw = (os.getenv("SUPERVISOR_CONTEXT_COMPACTION_ENABLED") or "").strip().lower()
        enabled = enabled_raw not in {"0", "false", "no", "off"}
        return cls(
            window_tokens=_int("SUPERVISOR_MODEL_CONTEXT_WINDOW_TOKENS", 200_000),
            compact_trigger_tokens=_int("SUPERVISOR_CONTEXT_COMPACT_TRIGGER_TOKENS", 80_000),
            compact_trigger_remaining_ratio=_float("SUPERVISOR_CONTEXT_COMPACT_TRIGGER_REMAINING_RATIO", 0.30),
            max_input_ratio=_float("SUPERVISOR_CONTEXT_MAX_INPUT_RATIO", 0.80),
            max_summary_tokens=_int("SUPERVISOR_CONTEXT_MAX_SUMMARY_TOKENS", 10_000),
            recent_message_count=_int("SUPERVISOR_CONTEXT_RECENT_MESSAGES", 24),
            min_compactable_tokens=_int("SUPERVISOR_CONTEXT_MIN_COMPACTABLE_TOKENS", 8_000),
            policy_version=(os.getenv("SUPERVISOR_CONTEXT_POLICY_VERSION") or "v2").strip() or "v2",
            enabled=enabled,
        )


@dataclass
class SessionContextCheckpoint:
    """One row of derived compaction state.

    Strict scope: (account_id, user_id, session_id, thread_id). Reads
    must re-check all four before exposing this row to the orchestrator.
    """

    checkpoint_id: str
    account_id: str
    user_id: str
    session_id: str
    thread_id: str
    up_to_message_id: str
    summary_text: str = ""
    retained_facts: list[dict[str, Any]] = field(default_factory=list)
    citations: list[dict[str, Any]] = field(default_factory=list)
    open_tasks: list[dict[str, Any]] = field(default_factory=list)
    approx_tokens: int = 0
    policy_version: str = ""
    created_at: str = field(default_factory=_now)


@dataclass
class SessionContextBundle:
    """Final, LLM-ready context."""

    # OpenAI-style messages: [{"role": ..., "content": ...}, ...]. Caller
    # must NOT append the user's current prompt — it is already the last
    # entry here.
    messages: list[dict[str, str]]
    checkpoint: SessionContextCheckpoint | None
    compacted: bool
    source_message_count: int
    approx_input_tokens: int

    def to_metadata(self) -> dict[str, Any]:
        """Non-sensitive context summary safe for `/api/submit` response
        and `INFO`-level logging (no original text, no summary text)."""
        return {
            "compacted": self.compacted,
            "checkpoint_id": self.checkpoint.checkpoint_id if self.checkpoint else "",
            "source_message_count": self.source_message_count,
            "approx_input_tokens": self.approx_input_tokens,
            "policy_version": self.checkpoint.policy_version if self.checkpoint else "",
        }


# ---------------------------------------------------------------------------
# Summarizer Protocol + default
# ---------------------------------------------------------------------------


@dataclass
class SummaryResult:
    """Output contract for any Summarizer impl.

    Free-text `summary_text` plus structured slots so refs survive even
    if the summarizer paraphrases sloppily. The manager rejects an empty
    result (treats it as "no compaction available this round").
    """

    summary_text: str = ""
    retained_facts: list[dict[str, Any]] = field(default_factory=list)
    citations: list[dict[str, Any]] = field(default_factory=list)
    open_tasks: list[dict[str, Any]] = field(default_factory=list)


class Summarizer(Protocol):
    """All summarizer implementations are async to leave room for an
    LLM-backed impl. Tests inject a deterministic fake here.

    ``max_summary_tokens`` is the new (v2) token-denominated budget;
    implementations should target that and self-truncate at the end.
    """

    async def summarize(
        self,
        *,
        messages_to_compact: list[ChatMessage],
        previous_summary: str,
        max_summary_tokens: int,
        policy_version: str,
    ) -> SummaryResult: ...


class NoopSummarizer:
    """Default summarizer that does nothing.

    Returns an empty `SummaryResult`. The manager treats an empty
    `summary_text` as "no usable compaction this round" and refuses to
    persist a checkpoint, so wiring this as the default keeps the
    runtime honest: when no LLM-backed summarizer is configured, we
    truncate the recent window rather than pretend we compressed older
    history.
    """

    async def summarize(
        self,
        *,
        messages_to_compact: list[ChatMessage],
        previous_summary: str,
        max_summary_tokens: int,
        policy_version: str,
    ) -> SummaryResult:
        del messages_to_compact, previous_summary, max_summary_tokens, policy_version
        return SummaryResult()


# ---------------------------------------------------------------------------
# SessionContextManager
# ---------------------------------------------------------------------------


# Hard limit: a summarizer cannot rewrite approval status / permissions
# even if it tries. This guard runs on every persisted checkpoint.
_FORBIDDEN_SUMMARY_PHRASES = (
    "已批准",
    "已审批",
    "已确认高风险",
    "高风险已确认",
    "高风险已批准",
    "sandbox 已放行",
    "sandbox 已授权",
    "已授权执行",
    "approved by user",
    "user approved",
    "user has approved",
    "approval granted",
    "high-risk approved",
    "sandbox authorized",
)


def _scrub_summary(text: str) -> str:
    """Strip approval-claims that a careless summarizer might add."""
    out = text
    for phrase in _FORBIDDEN_SUMMARY_PHRASES:
        if phrase in out:
            out = out.replace(phrase, "[redacted-approval-claim]")
    return out


def _filter_messages_for_context(messages: list[ChatMessage]) -> list[ChatMessage]:
    """Drop empty + error-bubble assistant messages from the LLM input."""
    kept: list[ChatMessage] = []
    for msg in messages:
        if not (msg.content or "").strip():
            continue
        if (msg.role or "").lower() not in {"user", "assistant", "system"}:
            continue
        meta = msg.metadata or {}
        if msg.role == "assistant" and meta.get("error"):
            continue
        kept.append(msg)
    return kept


def _render_checkpoint_system_message(ckpt: SessionContextCheckpoint) -> dict[str, str]:
    """Render a checkpoint as a single `system` turn.

    Structured fields are folded into the prompt so the LLM sees them
    even when the free-text summary truncated. The prompt is opinionated
    about facts vs. references — the summary is for disambiguation, not
    a substitute for citations.
    """
    parts: list[str] = [
        "以下是本对话历史的压缩摘要，用于帮助你理解指代和追问。",
        "摘要不是事实来源；任何具体的数字、日期、合同条款必须以本轮证据/citation 为准。",
        "未在本轮证据中出现的事实，即使摘要里提到，也不能直接引用。",
        "",
        f"[summary]\n{ckpt.summary_text.strip()}",
    ]
    if ckpt.retained_facts:
        parts.append(f"[retained_facts]\n{ckpt.retained_facts}")
    if ckpt.citations:
        refs = [
            {k: v for k, v in c.items() if k in {"file_id", "page", "source_id", "label"}} for c in ckpt.citations[:10]
        ]
        parts.append(f"[citations]\n{refs}")
    if ckpt.open_tasks:
        parts.append(f"[open_tasks]\n{ckpt.open_tasks}")
    return {"role": "system", "content": "\n".join(parts)}


class SessionContextManager:
    """Owns the multi-turn assembly + compaction flow.

    The store reference is taken at construction time — pass the same
    object used by `console_threads.get_thread_store()` so we share
    cache + locking.
    """

    def __init__(
        self,
        *,
        thread_store: ThreadStore,
        policy: SessionContextPolicy | None = None,
        summarizer: Summarizer | None = None,
    ) -> None:
        self._store = thread_store
        self._policy = policy or SessionContextPolicy.from_env()
        self._summarizer = summarizer or NoopSummarizer()

    # ---- helpers ----------------------------------------------------------

    @property
    def policy(self) -> SessionContextPolicy:
        return self._policy

    def _verify_scope(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        thread_id: str,
    ):
        """Hard scope check.

        Returns the resolved ChatThread on success. Raises:
          * ThreadNotFound / ThreadAccessDenied via the store for
            account/user mismatches.
          * SessionMismatch if the thread's persisted session_id does
            not match the request session.
        """
        if not account_id or not user_id or not session_id or not thread_id:
            raise ThreadAccessDenied("missing scope (account/user/session/thread)")
        thread = self._store.get_thread(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread_id,
        )
        if thread.session_id and thread.session_id != session_id:
            raise SessionMismatch(f"session {session_id!r} does not match thread session " f"{thread.session_id!r}")
        return thread

    # ---- public API -------------------------------------------------------

    async def build_context(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        thread_id: str,
        current_prompt: str,
    ) -> SessionContextBundle:
        """Build the messages array for one orchestrator turn.

        Compaction kicks in inline when the policy's OR-trigger fires.
        """
        self._verify_scope(
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            thread_id=thread_id,
        )

        ckpt = self._store.latest_checkpoint(
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            thread_id=thread_id,
        )

        all_messages = self._store.list_messages(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread_id,
            limit=10_000,
        )

        post_ckpt = self._messages_after(all_messages, ckpt)
        post_ckpt = _filter_messages_for_context(post_ckpt)

        prompt_text = (current_prompt or "").strip()
        current_tokens = (
            (approx_tokens(ckpt.summary_text) if ckpt else 0)
            + sum(approx_tokens(m.content or "") for m in post_ckpt)
            + approx_tokens(prompt_text)
        )

        # `history_tokens` is what compaction would actually fold up —
        # i.e. the prefix we'd drop from `post_ckpt` (the recent window
        # stays verbatim).
        keep_n = max(0, self._policy.recent_message_count)
        compactable_prefix = post_ckpt[:-keep_n] if keep_n > 0 else post_ckpt[:]
        history_tokens = sum(approx_tokens(m.content or "") for m in compactable_prefix)

        if not self._policy.should_compact(
            current_tokens=current_tokens,
            history_tokens=history_tokens,
        ):
            return self._assemble_bundle(
                ckpt=ckpt,
                recent=post_ckpt,
                current_prompt=prompt_text,
                source_message_count=len(all_messages),
            )

        new_ckpt = await self._compact_inline(
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            thread_id=thread_id,
            all_messages=all_messages,
            previous_checkpoint=ckpt,
        )
        post_new = self._messages_after(all_messages, new_ckpt or ckpt)
        post_new = _filter_messages_for_context(post_new)
        return self._assemble_bundle(
            ckpt=new_ckpt or ckpt,
            recent=post_new,
            current_prompt=prompt_text,
            source_message_count=len(all_messages),
        )

    async def compact_session(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        thread_id: str,
        force: bool = False,
    ) -> SessionContextCheckpoint | None:
        """Explicit compaction entry — used by `POST /api/threads/{id}/compact`.

        Returns the newly written checkpoint or ``None`` when there's
        nothing to compact (entirely inside the recent-message window).
        """
        self._verify_scope(
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            thread_id=thread_id,
        )
        all_messages = self._store.list_messages(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread_id,
            limit=10_000,
        )
        ckpt = self._store.latest_checkpoint(
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            thread_id=thread_id,
        )
        candidate = self._messages_after(all_messages, ckpt)
        candidate = _filter_messages_for_context(candidate)
        if not force and len(candidate) <= self._policy.recent_message_count:
            return None
        return await self._compact_inline(
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            thread_id=thread_id,
            all_messages=all_messages,
            previous_checkpoint=ckpt,
            force=force,
        )

    # ---- internals --------------------------------------------------------

    @staticmethod
    def _messages_after(
        all_messages: list[ChatMessage],
        ckpt: SessionContextCheckpoint | None,
    ) -> list[ChatMessage]:
        """Return everything strictly newer than ``ckpt.up_to_message_id``."""
        if ckpt is None or not ckpt.up_to_message_id:
            return list(all_messages)
        anchor = ckpt.up_to_message_id
        idx = -1
        for i, msg in enumerate(all_messages):
            if msg.message_id == anchor:
                idx = i
                break
        if idx < 0:
            return list(all_messages)
        return all_messages[idx + 1 :]

    def _assemble_bundle(
        self,
        *,
        ckpt: SessionContextCheckpoint | None,
        recent: list[ChatMessage],
        current_prompt: str,
        source_message_count: int,
    ) -> SessionContextBundle:
        messages: list[dict[str, str]] = []
        if ckpt and ckpt.summary_text:
            messages.append(_render_checkpoint_system_message(ckpt))
        # Trim from the oldest end so the freshest context wins when we
        # still overrun the input cap.
        recent_trimmed = list(recent)
        max_input = self._policy.max_input_tokens
        running = sum(approx_tokens(m.content or "") for m in recent_trimmed)
        if ckpt:
            running += approx_tokens(ckpt.summary_text)
        running += approx_tokens(current_prompt)
        while recent_trimmed and running > max_input:
            running -= approx_tokens(recent_trimmed[0].content or "")
            recent_trimmed.pop(0)
        for msg in recent_trimmed:
            messages.append({"role": msg.role, "content": msg.content})
        messages.append({"role": "user", "content": current_prompt})

        approx_input_tokens = approx_tokens("\n".join(m["content"] for m in messages))
        return SessionContextBundle(
            messages=messages,
            checkpoint=ckpt,
            compacted=ckpt is not None,
            source_message_count=source_message_count,
            approx_input_tokens=approx_input_tokens,
        )

    async def _compact_inline(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        thread_id: str,
        all_messages: list[ChatMessage],
        previous_checkpoint: SessionContextCheckpoint | None,
        force: bool = False,
    ) -> SessionContextCheckpoint | None:
        candidate = self._messages_after(all_messages, previous_checkpoint)
        candidate = _filter_messages_for_context(candidate)
        if not candidate:
            return previous_checkpoint

        keep_n = max(0, self._policy.recent_message_count)
        if not force and len(candidate) <= keep_n:
            return previous_checkpoint

        # Under force=True a caller has explicitly asked us to compact
        # *something*. If the thread is smaller than the recent-window
        # default the naive `candidate[:-keep_n]` slice would be empty
        # and we'd silently no-op — which feels broken from the API's
        # perspective. Shrink keep_n to "half of what we have" so we
        # still produce a checkpoint covering the older half. The
        # non-force path keeps the original "no-op if it fits in recent
        # window" behavior.
        if force and keep_n >= len(candidate):
            keep_n = max(0, len(candidate) // 2)

        to_compact = candidate[:-keep_n] if keep_n > 0 else candidate[:]
        if not to_compact:
            return previous_checkpoint

        result = await self._summarizer.summarize(
            messages_to_compact=to_compact,
            previous_summary=(previous_checkpoint.summary_text if previous_checkpoint else ""),
            max_summary_tokens=self._policy.max_summary_tokens,
            policy_version=self._policy.policy_version,
        )
        summary_text = _scrub_summary(result.summary_text or "").strip()
        if not summary_text:
            # Honest behavior: refuse to persist a degenerate checkpoint.
            return previous_checkpoint

        # Cap summary by token budget; we approximate with the same
        # estimator so the cap stays consistent across CJK / ASCII inputs.
        max_summary_chars = max(1, int(self._policy.max_summary_tokens * _NON_CJK_CHARS_PER_TOKEN))
        if approx_tokens(summary_text) > self._policy.max_summary_tokens:
            summary_text = summary_text[: max_summary_chars - 1] + "…"

        anchor = to_compact[-1].message_id
        new_ckpt = SessionContextCheckpoint(
            checkpoint_id=uuid.uuid4().hex,
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            thread_id=thread_id,
            up_to_message_id=anchor,
            summary_text=summary_text,
            retained_facts=list(result.retained_facts or []),
            citations=list(result.citations or []),
            open_tasks=list(result.open_tasks or []),
            approx_tokens=approx_tokens(summary_text),
            policy_version=self._policy.policy_version,
        )
        stored = self._store.append_checkpoint(
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            thread_id=thread_id,
            checkpoint=new_ckpt,
        )
        return stored


__all__ = [
    "SessionContextManager",
    "SessionContextPolicy",
    "SessionContextCheckpoint",
    "SessionContextBundle",
    "SessionMismatch",
    "SessionContextError",
    "Summarizer",
    "NoopSummarizer",
    "SummaryResult",
    "approx_tokens",
]
