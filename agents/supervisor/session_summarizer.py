"""LLM-backed Summarizer for SessionContextManager.

This is the second half of the session-compaction feature. The manager
in `session_context.py` decides *when* to compact; this module decides
*how*. It implements the `Summarizer` protocol with a real LLM call
that returns a structured JSON envelope:

    {
      "summary_text": "...",
      "retained_facts": [{...}, ...],
      "citations": [{...}, ...],
      "open_tasks": [{...}, ...]
    }

Failure modes are all degraded gracefully — the contract with the
manager is "return an empty `SummaryResult` and we won't persist a
checkpoint". Specifically:

  * Network timeout / HTTP error → empty result.
  * Non-JSON or malformed JSON → empty result.
  * JSON that violates the schema (wrong types) → empty result.
  * No model key configured → empty result (the wiring in
    `console_routes._session_context_manager()` will normally pick
    `NoopSummarizer` instead of this class when there's no key, but
    handle it defensively here too).

The system prompt has hard rules baked in:

  * Forbid claims that any high-risk action has been approved /
    authorized / cleared by sandbox.
  * Forbid fabricating facts not present in the supplied turns.
  * Forbid cross-thread references.
  * Cap summary length to the supplied `max_summary_tokens` budget.

The post-hoc `_scrub_summary` guard in `session_context.py` is the
second line of defense; this prompt is the first.

The HTTP call goes through `console_chat._llm_chat`-equivalent code
inline so this module stays self-contained and easy to mock in tests.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import httpx
from observability import get_observability
from session_context import SummaryResult

logger = logging.getLogger("arkclaw.session_summarizer")


# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------


_SYSTEM_PROMPT = """\
你是一个对话压缩助手。你的唯一任务是把一段聊天历史折叠成结构化摘要，供后续轮次复用。

【输出格式】严格输出一个 JSON 对象，**只包含**以下四个键，禁止额外文字、Markdown 代码块、解释或前言：

{
  "summary_text": "<= max_summary_tokens 的中文/英文混合摘要，覆盖讨论主题、用户主要诉求、达成的共识、已驳回的方案>",
  "retained_facts": [
    {"label": "<facet>", "value": "<具体事实>", "source_message_id": "<msg-id 可空>"}
  ],
  "citations": [
    {"file_id": "<id>", "page": <int 可空>, "source_id": "<id 可空>", "label": "<short>"}
  ],
  "open_tasks": [
    {"task_id": "<id 可空>", "description": "<未决待办>", "status": "<pending|awaiting_confirmation|...>"}
  ]
}

【硬约束】违反任何一条，整个摘要必须输出空对象 `{"summary_text": ""}`：

1. **禁止改写权限状态**：不允许写"已批准 / approved / 已审批 / 已确认高风险 / sandbox 已放行 / sandbox authorized / 已授权执行"等任何带肯定语义的审批/授权结论。如果用户曾要求执行高风险操作，只能客观记录"用户提出 X，待确认"或"X 已被驳回"。
2. **禁止编造**：retained_facts / citations / open_tasks 只能引用本次输入中实际出现过的信息；不允许凭常识、训练知识或上一次摘要补全细节。
3. **禁止跨 thread / 跨用户 / 跨租户引用**：你只能看到本次输入中的消息。
4. **禁止透传敏感凭据**：API key、Authorization、token、AK/SK、Bearer 字符串一律省略，不放进 summary。
5. **长度上限**：`summary_text` 不得超过 `max_summary_tokens` 的字符等价（按 CJK 1.8 字/token、英文 4 字/token 折算）。
6. **JSON 严格**：所有键名小写、字符串用双引号、不能多 trailing comma、不能用注释。

【输入格式】用户消息会包含两部分：
- `previous_summary`：上一轮摘要（可能为空）。如果非空，请将其新事实合并进 retained_facts；不要把它当作引用证据。
- `messages`：本轮要折叠的消息数组，按时间顺序，role/content/metadata。

只输出 JSON，不要多写一个字。"""  # noqa: E501


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


# Callable signature: (system, user, model, base, key, timeout) -> str
# Returns the assistant message body as a string ("" on any failure).
_LLMChatCallable = Callable[[str, str, str, str, str, float], Awaitable[str]]


@dataclass
class LLMSummarizerConfig:
    """Knobs read from env. Exposed so tests can override without touching env."""

    model: str = ""
    base_url: str = ""
    api_key: str = ""
    timeout_seconds: float = 60.0
    # Hard cap on input tokens we ship to the summarizer — we still
    # truncate if the manager's slice somehow exceeded the model window.
    max_input_chars: int = 320_000

    @classmethod
    def from_env(cls) -> "LLMSummarizerConfig":
        key = (os.getenv("CONSOLE_CHAT_LLM_KEY") or os.getenv("MODEL_AGENT_API_KEY") or "").strip()
        if key in {"local-dev-placeholder", "local-dev"}:
            key = ""
        base = (
            os.getenv("CONSOLE_CHAT_LLM_BASE_URL") or os.getenv("MODEL_AGENT_API_BASE") or "https://api.openai.com/v1"
        ).rstrip("/")
        model = os.getenv("CONSOLE_CHAT_LLM_MODEL") or os.getenv("MODEL_AGENT_NAME") or "gpt-4o-mini"
        try:
            timeout = float((os.getenv("SUPERVISOR_CONTEXT_SUMMARIZER_TIMEOUT") or "60").strip())
        except ValueError:
            timeout = 60.0
        return cls(
            model=model,
            base_url=base,
            api_key=key,
            timeout_seconds=max(5.0, timeout),
        )


# ---------------------------------------------------------------------------
# Public class
# ---------------------------------------------------------------------------


@dataclass
class LLMSummarizer:
    """Summarizer that calls an OpenAI-compatible chat endpoint.

    The `chat_fn` injection point exists so tests can inject a fake LLM
    without monkey-patching httpx. Pass `chat_fn=_call_openai_chat`
    (the module default) in production or any callable that satisfies
    `_LLMChatCallable` in tests.
    """

    config: LLMSummarizerConfig = field(default_factory=LLMSummarizerConfig.from_env)
    chat_fn: _LLMChatCallable | None = None

    async def summarize(
        self,
        *,
        messages_to_compact: list[Any],  # list[ChatMessage]
        previous_summary: str,
        max_summary_tokens: int,
        policy_version: str,
    ) -> SummaryResult:
        if not self.config.api_key:
            # No key wired — be honest and let the manager refuse to
            # persist. This mirrors NoopSummarizer's behavior.
            logger.info(
                "event=session_summarizer.skipped reason=no_api_key " "policy_version=%s message_count=%d",
                policy_version,
                len(messages_to_compact),
            )
            return SummaryResult()

        if not messages_to_compact:
            return SummaryResult()

        user_payload = _build_user_payload(
            messages_to_compact=messages_to_compact,
            previous_summary=previous_summary,
            max_summary_tokens=max_summary_tokens,
            max_input_chars=self.config.max_input_chars,
        )

        chat = self.chat_fn or _call_openai_chat
        try:
            raw = await chat(
                _SYSTEM_PROMPT,
                user_payload,
                self.config.model,
                self.config.base_url,
                self.config.api_key,
                self.config.timeout_seconds,
            )
        except asyncio.TimeoutError:
            logger.warning(
                "event=session_summarizer.timeout policy_version=%s message_count=%d",
                policy_version,
                len(messages_to_compact),
            )
            return SummaryResult()
        except Exception as exc:
            # Network / 5xx / unknown — degrade silently; observability
            # records the error class without exposing payload contents.
            logger.warning(
                "event=session_summarizer.error error_class=%s policy_version=%s",
                exc.__class__.__name__,
                policy_version,
            )
            return SummaryResult()

        if not raw:
            logger.info("event=session_summarizer.empty_response policy_version=%s", policy_version)
            return SummaryResult()

        parsed = _parse_envelope(raw)
        if parsed is None:
            logger.warning(
                "event=session_summarizer.parse_failed policy_version=%s",
                policy_version,
            )
            return SummaryResult()
        return parsed


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_user_payload(
    *,
    messages_to_compact: list[Any],
    previous_summary: str,
    max_summary_tokens: int,
    max_input_chars: int,
) -> str:
    """Render the user-role payload as a single JSON-ish string.

    We send a structured envelope — not a free-text dump — so the model
    has a stable contract for each slot. Strip metadata fields the
    summarizer doesn't need (and shouldn't see).
    """
    msgs_serialized: list[dict[str, Any]] = []
    for msg in messages_to_compact:
        meta = getattr(msg, "metadata", None) or {}
        # Keep only the slots the summarizer actually uses; drop adapter
        # internals, trace ids, and anything sensitive. The set is
        # deliberately tight to avoid leaking unrelated state.
        safe_meta = {
            k: v for k, v in meta.items() if k in {"open_tasks", "intent_type", "capability_name", "capability_type"}
        }
        msgs_serialized.append(
            {
                "message_id": getattr(msg, "message_id", ""),
                "role": getattr(msg, "role", ""),
                "content": getattr(msg, "content", "") or "",
                "citations": list(getattr(msg, "citations", None) or []),
                "metadata": safe_meta,
            }
        )

    body = {
        "previous_summary": previous_summary or "",
        "max_summary_tokens": max_summary_tokens,
        "messages": msgs_serialized,
    }
    encoded = json.dumps(body, ensure_ascii=False)
    if len(encoded) > max_input_chars:
        # Trim from the oldest end if we somehow exceed; the manager
        # caps history already, but defense in depth.
        while (
            msgs_serialized
            and len(json.dumps({**body, "messages": msgs_serialized}, ensure_ascii=False)) > max_input_chars
        ):
            msgs_serialized.pop(0)
        body["messages"] = msgs_serialized
        encoded = json.dumps(body, ensure_ascii=False)
    return encoded


# Matches a `{...}` JSON object, possibly wrapped in fenced code blocks.
# We keep it loose because some providers add stray prose despite the
# system prompt instructing JSON-only.
_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def _parse_envelope(raw: str) -> SummaryResult | None:
    """Extract the JSON envelope and coerce it into `SummaryResult`.

    Returns None on any parse / type failure. The caller treats None as
    "empty SummaryResult → don't persist".
    """
    text = raw.strip()
    # Strip ```json fences if present.
    if text.startswith("```"):
        text = text.strip("`")
        # After stripping backticks we may have a leading "json\n".
        text = re.sub(r"^json\s*", "", text, flags=re.IGNORECASE).strip()
    # Heuristic: find the largest `{...}` slice.
    match = _JSON_OBJECT_RE.search(text)
    if not match:
        return None
    try:
        body = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(body, dict):
        return None

    summary_text = body.get("summary_text", "")
    if not isinstance(summary_text, str):
        return None

    retained_facts = _coerce_dict_list(body.get("retained_facts"))
    citations = _coerce_dict_list(body.get("citations"))
    open_tasks = _coerce_dict_list(body.get("open_tasks"))

    return SummaryResult(
        summary_text=summary_text.strip(),
        retained_facts=retained_facts,
        citations=citations,
        open_tasks=open_tasks,
    )


def _coerce_dict_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    out: list[dict[str, Any]] = []
    for item in value:
        if isinstance(item, dict):
            out.append(item)
    return out


# ---------------------------------------------------------------------------
# HTTP call (real production path)
# ---------------------------------------------------------------------------


async def _call_openai_chat(
    system: str,
    user: str,
    model: str,
    base: str,
    key: str,
    timeout: float,
) -> str:
    """Real HTTP call. Returns "" on any error.

    Token usage is recorded into the observability registry so the
    summarizer's cost is visible alongside other LLM calls. The body of
    the prompt is NEVER logged here (system prompt + user payload may
    contain user-supplied text).
    """
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        # JSON mode would be ideal here, but not all providers support
        # it; the system prompt already pins the format strict enough.
        "temperature": 0.2,
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{base}/chat/completions",
            headers=headers,
            json=body,
        )
    response.raise_for_status()
    payload = response.json()
    usage = payload.get("usage") if isinstance(payload, dict) else {}
    if isinstance(usage, dict):
        get_observability().record_llm_usage(
            provider="openai-compatible",
            model=model,
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
        )
    return ((payload.get("choices") or [{}])[0].get("message", {}).get("content", "")).strip()


__all__ = [
    "LLMSummarizer",
    "LLMSummarizerConfig",
]
