"""Chat orchestration for the test console.

Bridges the gap between "raw LLM chat" and "full Planner/Executor pipeline":

  1. Run `TenantIntentRouter` to classify the prompt (deterministic, no LLM).
  2. If intent points at a wired adapter capability, dispatch that adapter
     directly (file_qa / multimodal / mcp / skills_sandbox) and stream
     progress events through ProgressBus.
  3. Compose the final assistant message:
        - direct_answer → call MODEL_AGENT_* if configured, else echo
        - adapter ran → optional LLM synthesis on top of the citation pack
          ("answer the question grounded in these snippets") if a key is
          configured, else hand back the structured citation summary.

This is intentionally simpler than `PlanAgent.exec_plan_task`: it produces
a single-step decision, not a full DAG. That covers ~80% of single-turn
chat asks; multi-step plans still flow through driver `/run_task`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field

# Forward reference only — bundle is constructed in console_routes (so it
# can talk to the live thread store) and threaded through; importing it
# here would force every test that builds a ChatOrchestrator to also have
# a thread store wired up.
from typing import TYPE_CHECKING, Any

import httpx
from capability_registry import AdapterRequest, CapabilityDescriptor, CapabilityType
from console_state import ConsoleState
from observability import get_current_trace_id, get_observability, record_adapter_result
from progress_bus import ProgressEvent

from intent.router import TenantIntentRouter
from intent.schemas import GroundingStatus
from intent.tenant_context import TenantIntentContextLoader

logger = logging.getLogger("arkclaw.console_chat")


def _scrub_body(text: str, secrets: tuple[str, ...]) -> str:
    """Truncate + redact known secrets from an HTTP response body before
    putting it in a WARNING log. The chat completions response body can
    contain provider-specific error envelopes that mention the model
    name, request id, or — on misconfigured proxies — the bearer key
    we just sent. Redact defensively."""
    out = (text or "")[:512]
    for needle in secrets:
        if needle:
            out = out.replace(needle, "<redacted>")
    return out


if TYPE_CHECKING:
    from session_context import SessionContextBundle


# ---- grounding verifier ------------------------------------------------
#
# Heuristic check that runs over the LLM's synthesised answer to catch the
# two cheap-to-spot hallucination signals: (a) the model wrote a fact-shaped
# sentence (number, date, money, clause name) without an inline `[N]`
# citation, or (b) it cited an index that doesn't exist in the citation
# pack. This is a pattern-based first cut — a full NLI-style grounding
# model is out of scope for this MR. The signal flows out through the
# `backend` tag so the SPA can render a badge later.

_ABSTAIN_PHRASES: tuple[str, ...] = (
    "基于现有材料无法回答",
    "证据不足",
    "无法回答",
    "材料中未提及",
    "材料未提及",
    "no relevant evidence",
    "cannot answer",
)

_CITE_REF_RE = re.compile(r"\[(\d+)\]")

# Sentences containing any of these patterns get the "hard fact" treatment
# (must be paired with at least one [N] ref).
_HARD_FACT_RE = re.compile(
    r"\d{2,}"  # multi-digit number
    r"|\d{4}年|\d{1,2}月|\d{1,2}日"  # CN date
    r"|\d{4}-\d{2}-\d{2}"  # ISO date
    r"|Q[1-4]\b"  # fiscal quarter
    r"|[¥￥$]|RMB|USD|元|万元|亿|百万"  # currency / money words
    r"|\d+\s*%"  # percent
    r"|条款|协议|合同|SLA|NDA|期限|deadline|due date"  # clause keywords
)

_SENTENCE_SPLIT_RE = re.compile(r"[。！？.!?]+")


def _match_file_by_name(prompt: str, files: list[Any]) -> Any | None:
    """Return the first file whose name (or stem) appears in `prompt`.

    Strategy:
      1. Exact (case-insensitive) substring match on the full filename.
      2. Substring match on the stem (filename without the last extension).
      3. Pick the LONGEST matching name when multiple files match — a
         user asking about "supplier_contract" probably means the file
         called "supplier_contract.pdf", not "supplier.pdf".

    `files` is a list of FileRecord-like objects with a `.name` attribute.
    Returns the matched record, or None.
    """
    if not prompt or not files:
        return None
    lowered_prompt = prompt.lower()
    matches: list[tuple[int, Any]] = []
    for f in files:
        raw_name = (getattr(f, "name", "") or "").strip()
        if not raw_name:
            continue
        lower_name = raw_name.lower()
        if lower_name and lower_name in lowered_prompt:
            matches.append((len(lower_name), f))
            continue
        # Try the stem — `report 2025.pdf` → `report 2025`. Same lowercase.
        if "." in lower_name:
            stem = lower_name.rsplit(".", 1)[0].strip()
            if stem and len(stem) >= 3 and stem in lowered_prompt:
                matches.append((len(stem), f))
    if not matches:
        return None
    # Longest matching name first — more specific reference wins.
    matches.sort(key=lambda pair: pair[0], reverse=True)
    return matches[0][1]


def _check_grounding(*, answer: str, citations: list[dict[str, Any]]) -> dict[str, Any]:
    """Score an LLM-synthesised answer against the citation pack.

    Returns a dict with:
      * `abstain` — True when the answer contains any of the explicit
        "I can't answer from this evidence" phrases AND is short enough
        (<300 chars) that it's plausibly a real abstain rather than a
        long answer that mentioned the phrase in passing.
      * `referenced` — set of citation indices the answer actually cited.
      * `ungrounded_spans` — list of sentence fragments that look like
        hard facts but carry no `[N]` ref (or cite a non-existent index).
      * `ungrounded_ratio` — len(ungrounded_spans) / max(1, hard_facts_total).
    """
    text = (answer or "").strip()
    if not text:
        return {
            "abstain": False,
            "referenced": set(),
            "ungrounded_spans": [],
            "ungrounded_ratio": 0.0,
        }

    abstain = False
    if len(text) < 300:
        lowered = text.lower()
        for phrase in _ABSTAIN_PHRASES:
            needle = phrase.lower()
            if needle and needle in lowered:
                abstain = True
                break

    referenced: set[int] = set()
    out_of_range_refs: list[str] = []
    max_idx = len(citations or [])
    for m in _CITE_REF_RE.finditer(text):
        try:
            idx = int(m.group(1))
        except ValueError:
            continue
        if 1 <= idx <= max_idx:
            referenced.add(idx)
        else:
            out_of_range_refs.append(m.group(0))

    ungrounded_spans: list[str] = list(out_of_range_refs)
    hard_fact_total = 0
    for raw_sentence in _SENTENCE_SPLIT_RE.split(text):
        sentence = raw_sentence.strip()
        if not sentence:
            continue
        if not _HARD_FACT_RE.search(sentence):
            continue
        hard_fact_total += 1
        if not _CITE_REF_RE.search(sentence):
            # 80 chars is enough to identify the offending sentence in logs
            # without dumping the whole answer.
            ungrounded_spans.append(sentence[:80])

    ungrounded_ratio = (len(ungrounded_spans) / hard_fact_total) if hard_fact_total else 0.0
    return {
        "abstain": abstain,
        "referenced": referenced,
        "ungrounded_spans": ungrounded_spans,
        "ungrounded_ratio": ungrounded_ratio,
    }


@dataclass
class ChatTurn:
    answer: str
    intent_type: str
    grounding_status: str
    capability_name: str = ""
    capability_type: str = ""
    citations: list[dict[str, Any]] = field(default_factory=list)
    adapter_result: dict[str, Any] | None = None
    backend: str = "fallback"  # llm:<model> | echo | adapter:<type>
    notes: list[str] = field(default_factory=list)
    # When set, `chat_stream_route` performs the actual LLM call
    # streaming-style instead of replaying a cached answer. Keeps the
    # task contract identical for the SPA (it always opens an SSE) while
    # letting slow long-form generations stream tokens as they land.
    deferred_llm: dict[str, Any] | None = None


class ChatOrchestrator:
    def __init__(self, state: ConsoleState) -> None:
        self.state = state
        context_loader = TenantIntentContextLoader(state.capability_registry)

        def _file_name_provider(account_id: str, user_id: str) -> list[str]:
            # Surface ALL of the user's uploaded filenames (any session)
            # to the router so prompts like "解读下 supplier_contract"
            # route to file_qa even without explicit "文件 / 文档" words.
            try:
                records = state.metadata_store.list_for_user(
                    account_id=account_id,
                    user_id=user_id,
                    limit=50,
                )
            except Exception:
                return []
            return [r.name for r in records if (r.name or "").strip()]

        self.router = TenantIntentRouter(
            context_loader=context_loader,
            file_name_provider=_file_name_provider,
        )

    async def run(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
        prompt: str,
        history: list[dict[str, Any]] | None = None,
        bundle: "SessionContextBundle | None" = None,
    ) -> ChatTurn:
        bus = self.state.progress_bus
        trace_id = get_current_trace_id()
        await bus.publish(
            ProgressEvent(
                event_type="task.started",
                account_id=account_id,
                task_id=task_id,
                status="running",
                payload={"mode": "chat", "stage": "intent"},
                trace_id=trace_id,
            )
        )

        grounded = self.router.route(prompt=prompt, account_id=account_id, user_id=user_id)
        intent_type = grounded.decision.intent_type.value

        await bus.publish(
            ProgressEvent(
                event_type="step.transition",
                account_id=account_id,
                task_id=task_id,
                step_id="intent",
                status="completed",
                payload={"intent_type": intent_type, "grounding": grounded.status.value},
                trace_id=trace_id,
            )
        )

        # Pick the first allowed capability candidate, if any.
        chosen_cap = grounded.allowed_capabilities[0] if grounded.allowed_capabilities else None
        capability_name = chosen_cap.name if chosen_cap else ""
        capability_type = chosen_cap.type if chosen_cap else ""

        # If routing said "use a real adapter" and we have it, run it.
        adapter_result: dict[str, Any] | None = None
        notes: list[str] = []
        if (
            grounded.status == GroundingStatus.ALLOWED
            and chosen_cap is not None
            and capability_type
            in {
                CapabilityType.MCP.value,
                CapabilityType.SKILLS_SANDBOX.value,
                CapabilityType.FILE_QA.value,
                CapabilityType.MULTIMODAL.value,
            }
        ):
            adapter_result = await self._dispatch_adapter(
                account_id=account_id,
                user_id=user_id,
                session_id=session_id,
                task_id=task_id,
                capability_name=capability_name,
                capability_type=capability_type,
                prompt=prompt,
            )

        # Build the answer. When a SessionContextBundle was passed in,
        # its `messages` array is the canonical multi-turn input — it
        # already encodes prior turns + any compaction system message +
        # the current prompt as the trailing user turn. Adapters (MCP /
        # sandbox / file_qa) still receive only the raw `prompt`; chat
        # history must not be silently shipped to external tools.
        composed_messages = (
            list(bundle.messages)
            if bundle is not None
            else _normalize_history(history) + [{"role": "user", "content": prompt}]
        )
        answer, backend, deferred_llm = await self._compose_answer(
            prompt=prompt,
            intent_type=intent_type,
            adapter_result=adapter_result,
            capability_name=capability_name,
            messages=composed_messages,
        )

        if grounded.status != GroundingStatus.ALLOWED and grounded.blocked_reasons:
            notes.append("intent grounding blocked: " + "; ".join(grounded.blocked_reasons))
        if grounded.guidance:
            notes.append(grounded.guidance)

        await bus.publish(
            ProgressEvent(
                event_type="task.completed",
                account_id=account_id,
                task_id=task_id,
                status="completed",
                payload={"intent_type": intent_type, "backend": backend},
                trace_id=trace_id,
            )
        )

        citations = (adapter_result.get("metadata") or {}).get("citations", []) if adapter_result else []
        return ChatTurn(
            answer=answer,
            intent_type=intent_type,
            grounding_status=grounded.status.value,
            capability_name=capability_name,
            capability_type=capability_type,
            citations=citations,
            adapter_result=adapter_result,
            backend=backend,
            notes=notes,
            deferred_llm=deferred_llm,
        )

    # ---- adapter dispatch ------------------------------------------------

    async def _dispatch_adapter(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
        capability_name: str,
        capability_type: str,
        prompt: str,
    ) -> dict[str, Any] | None:
        adapter = {
            CapabilityType.MCP.value: self.state.mcp,
            CapabilityType.SKILLS_SANDBOX.value: self.state.sandbox,
            CapabilityType.FILE_QA.value: self.state.file_qa,
            CapabilityType.MULTIMODAL.value: self.state.multimodal,
        }.get(capability_type)
        if adapter is None:
            return None

        capability = self.state.capability_registry.get(capability_name) or CapabilityDescriptor(
            name=capability_name, type=capability_type
        )
        metadata = self._build_metadata(
            capability_type=capability_type,
            capability_name=capability_name,
            prompt=prompt,
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
        )
        metadata.setdefault("trace_id", get_current_trace_id())

        bus = self.state.progress_bus
        trace_id = get_current_trace_id()
        await bus.publish(
            ProgressEvent(
                event_type="step.transition",
                account_id=account_id,
                task_id=task_id,
                step_id="adapter",
                status="running",
                capability_type=capability_type,
                capability_name=capability_name,
                trace_id=trace_id,
            )
        )
        start = time.perf_counter()
        try:
            result = await adapter.execute(
                AdapterRequest(
                    capability=capability,
                    task_id=task_id,
                    step_id="adapter",
                    account_id=account_id,
                    user_id=user_id,
                    session_id=session_id,
                    root_goal=prompt,
                    task_prompt=prompt,
                    context="",
                    deps=[],
                    metadata=metadata,
                )
            )
            record_adapter_result(
                capability_type=capability_type,
                capability_name=capability_name,
                result=result,
                duration_ms=(time.perf_counter() - start) * 1000,
            )
            await bus.publish(
                ProgressEvent(
                    event_type="step.transition",
                    account_id=account_id,
                    task_id=task_id,
                    step_id="adapter",
                    status=str(result.get("state") or "completed"),
                    capability_type=capability_type,
                    capability_name=capability_name,
                    trace_id=trace_id,
                )
            )
            return result
        except Exception as exc:
            get_observability().record_adapter_call(
                capability_type=capability_type,
                capability_name=capability_name,
                state="failed",
                duration_ms=(time.perf_counter() - start) * 1000,
            )
            await bus.publish(
                ProgressEvent(
                    event_type="step.transition",
                    account_id=account_id,
                    task_id=task_id,
                    step_id="adapter",
                    status="failed",
                    capability_type=capability_type,
                    capability_name=capability_name,
                    payload={"error": str(exc)[:256]},
                    trace_id=trace_id,
                )
            )
            return {
                "state": "failed",
                "result": f"adapter error: {exc}",
                "metadata": {"error_class": exc.__class__.__name__},
            }

    def _build_metadata(
        self,
        *,
        capability_type: str,
        capability_name: str,
        prompt: str,
        account_id: str,
        user_id: str,
        session_id: str,
    ) -> dict[str, Any]:
        if capability_type == CapabilityType.FILE_QA.value:
            # Auto-bind ONE file. Priority:
            #   1. A file whose name (or filename stem) appears in the
            #      user's prompt — they explicitly referenced it, so this
            #      is the closest thing we have to "intent".
            #   2. The most-recent file in the CURRENT thread.
            #   3. The most-recent file across the user's entire library.
            # Why name-match first: TF-IDF retrieval on the chunk index
            # requires query/content token overlap. When a user uploads
            # e.g. github-recovery-codes.txt (hex-only content) and asks
            # in Chinese "关于 ...txt 这个文档有什么发现", there's zero
            # token overlap → search returns nothing → user thinks the
            # system is broken. Honouring the filename mention picks the
            # right file even when its content doesn't lexically match.
            recent_files = self.state.metadata_store.list_for_user(
                account_id=account_id,
                user_id=user_id,
                session_id=session_id,
                limit=5,
            )
            text_files = [f for f in recent_files if not (f.mime_type or "").startswith("image/")]
            wider = self.state.metadata_store.list_for_user(
                account_id=account_id,
                user_id=user_id,
                limit=10,
            )
            wider_text = [f for f in wider if not (f.mime_type or "").startswith("image/") and f.is_active()]

            named_match = _match_file_by_name(prompt, text_files) or _match_file_by_name(prompt, wider_text)
            if named_match is not None:
                # The file was uploaded in this thread → no notice (user
                # knows the context). Other-thread file → notice so user
                # sees we crossed the session boundary intentionally.
                in_current = any(f.file_id == named_match.file_id for f in text_files)
                md: dict[str, Any] = {
                    "mode": "explicit_files",
                    "file_ids": [named_match.file_id],
                    "question": prompt,
                }
                if not in_current:
                    md["auto_bind_notice"] = f"📎 已按你提到的文件名匹配到：**{named_match.name}**（来自其他对话）。"
                return md
            if text_files:
                picked = text_files[0]
                return {
                    "mode": "explicit_files",
                    "file_ids": [picked.file_id],
                    "question": prompt,
                }
            # Empty current session — widen to user-wide, again top-1.
            if wider_text:
                picked = wider_text[0]
                return {
                    "mode": "explicit_files",
                    "file_ids": [picked.file_id],
                    "question": prompt,
                    "auto_bind_notice": (
                        f"📎 当前对话未上传文件，已自动引用你最近的一个文件：**{picked.name}**。"
                        "若要换其他文件或同时查询多份，请在左侧文件列表点击选中。"
                    ),
                }
            return {"mode": "session_recent", "question": prompt}

        if capability_type == CapabilityType.MULTIMODAL.value:
            # Same two-tier auto-bind as file_qa: prefer images uploaded
            # in the current thread; if none, widen to user-wide and
            # surface an auto_bind_notice so the user knows which image
            # was picked up.
            scoped = [
                f
                for f in self.state.metadata_store.list_for_user(
                    account_id=account_id,
                    user_id=user_id,
                    session_id=session_id,
                    limit=5,
                )
                if (f.mime_type or "").startswith("image/")
            ]
            if scoped:
                return {"file_id": scoped[0].file_id, "question": prompt}
            wider_images = [
                f
                for f in self.state.metadata_store.list_for_user(
                    account_id=account_id,
                    user_id=user_id,
                    limit=10,
                )
                if (f.mime_type or "").startswith("image/") and f.is_active()
            ]
            if wider_images:
                picked = wider_images[0]
                return {
                    "file_id": picked.file_id,
                    "question": prompt,
                    "auto_bind_notice": (
                        f"📎 当前对话未上传图片，已自动引用你最近的图片：{picked.name}。"
                        "若想换其他图片，请在左侧文件列表选中后再问。"
                    ),
                }
            return {"question": prompt, "scope_fallback": "none"}

        if capability_type == CapabilityType.MCP.value:
            # Best effort: try JSON, else assume {text: prompt}.
            try:
                parsed = json.loads(prompt)
                if isinstance(parsed, dict):
                    return {"arguments": parsed}
            except (ValueError, TypeError):
                pass
            return {"arguments": {"text": prompt}}

        if capability_type == CapabilityType.SKILLS_SANDBOX.value:
            try:
                parsed = json.loads(prompt)
                if isinstance(parsed, dict):
                    return {"skill_id": capability_name, "inputs": parsed}
            except (ValueError, TypeError):
                pass
            return {"skill_id": capability_name, "inputs": {"text": prompt}}

        return {}

    # ---- answer composition ----------------------------------------------

    async def _compose_answer(
        self,
        *,
        prompt: str,
        intent_type: str,
        adapter_result: dict[str, Any] | None,
        capability_name: str,
        messages: list[dict[str, str]] | None = None,
    ) -> tuple[str, str, dict[str, Any] | None]:
        """Return (answer, backend, deferred_llm).

        `deferred_llm` is non-None only when we want the SSE route to
        do the actual LLM call streaming-style instead of blocking here
        for the full response. Today this fires on the direct_answer +
        LLM-key path — the typical "write me 5000 chars …" prompt used
        to hit `_llm_chat`'s 30 s timeout. The SSE route below now opens
        a real `stream: true` completion and forwards token deltas, so
        the user sees progress instead of a `(LLM 调用失败)` stub.

        Adapter paths (file_qa / multimodal / mcp / sandbox) keep
        returning a fully-formed `answer` because the adapter already
        produced it — there's nothing for the streaming layer to defer.
        """
        llm_key, llm_base, llm_model = _llm_config()
        messages = list(messages or [{"role": "user", "content": prompt}])

        if adapter_result is not None:
            adapter_metadata = adapter_result.get("metadata") or {}
            citations = adapter_metadata.get("citations") or []
            raw = adapter_result.get("result") or ""
            state = adapter_result.get("state") or ""
            if state == "failed":
                return f"⚠ {capability_name} 失败：{raw}", f"adapter:{capability_name}", None
            # Passthrough: when file_qa returned its own grouped-markdown
            # answer with real hits in explicit_files or cross_file mode,
            # `raw` IS the production-shape answer (rendered by
            # _render_citations_summary). Re-rendering through the LLM is
            # pure hallucination risk; skip synth and return raw verbatim.
            mode = str(adapter_metadata.get("mode") or "")
            try:
                hit_count = int(adapter_metadata.get("hit_count") or 0)
            except (TypeError, ValueError):
                hit_count = 0
            if mode in {"explicit_files", "cross_file"} and hit_count > 0 and raw:
                return raw, f"adapter:{capability_name}", None
            if llm_key and citations:
                synthesized = await _llm_synthesize(
                    prompt=prompt,
                    citations=citations,
                    history_messages=messages[:-1],
                    llm_key=llm_key,
                    llm_base=llm_base,
                    llm_model=llm_model,
                )
                if synthesized:
                    grounding = _check_grounding(answer=synthesized, citations=citations)
                    if grounding["abstain"]:
                        # Model said it can't answer from the evidence — surface
                        # the raw adapter markdown so the user still sees the
                        # citations rather than a bare "无法回答" bubble.
                        return raw or synthesized, f"adapter+llm:{llm_model}:abstain", None
                    if grounding["ungrounded_spans"]:
                        logger.info(
                            "event=llm_synthesize.ungrounded model=%s spans=%d ratio=%.2f",
                            llm_model,
                            len(grounding["ungrounded_spans"]),
                            grounding["ungrounded_ratio"],
                        )
                        return synthesized, f"adapter+llm:{llm_model}:partial", None
                    return synthesized, f"adapter+llm:{llm_model}:grounded", None
            # Fallback: hand back the adapter's own rendered text.
            return raw or "(adapter returned empty)", f"adapter:{capability_name}", None

        # direct_answer / clarification / unsupported / no-match → straight LLM.
        if llm_key:
            # Defer to the SSE route — the actual LLM call happens in
            # `chat_stream_route`, which streams content deltas back to
            # the SPA. We hand back an empty answer + the messages we
            # would have sent; the route picks them up when the SPA
            # opens the stream. The model name is reported in `backend`
            # so the UI still shows `llm:<model>` immediately.
            deferred = {
                "kind": "direct",
                "messages": list(messages),
                "model": llm_model,
            }
            return "", f"llm:{llm_model}", deferred
        return (
            (
                f"（无 LLM key & 未路由到 adapter）你说的是：{prompt!r}\n"
                f"intent={intent_type}\n"
                f"配 MODEL_AGENT_API_KEY 后会真接 LLM。"
            ),
            "echo",
            None,
        )


# ---- helpers ----------------------------------------------------------

# History budget: keep the LLM call bounded regardless of how big the
# thread has grown. Tuned for short Chinese turns + the occasional dump
# of citations; bumps would need to be paired with a real token counter.
_MAX_HISTORY_TURNS = 8  # roughly the last 4 exchanges
_MAX_TURN_CHARS = 4000  # one outlier turn can't dominate
_MAX_TOTAL_HISTORY_CHARS = 24000


def _normalize_history(
    history: list[dict[str, Any]] | None,
) -> list[dict[str, str]]:
    """Filter and clip persisted thread messages into the shape the LLM expects.

    Accepts whatever `_thread_store().list_messages` returns (dicts or
    dataclasses with `role`/`content`/`metadata`). Drops:
      * empty content,
      * roles outside {user, assistant, system},
      * assistant messages flagged as errors (`metadata.error == True`) —
        feeding "⚠ adapter failed" lines back to the model would teach it
        to repeat the failure mode.
    Keeps at most the last `_MAX_HISTORY_TURNS` qualifying turns, with
    each turn clipped to `_MAX_TURN_CHARS`; rolls the running total
    against `_MAX_TOTAL_HISTORY_CHARS` from the newest end.
    """
    if not history:
        return []
    normalized: list[dict[str, str]] = []
    for entry in history:
        # Allow both ChatMessage dataclasses (.role/.content/.metadata) and dicts.
        if hasattr(entry, "role"):
            role = getattr(entry, "role", "") or ""
            content = getattr(entry, "content", "") or ""
            meta = getattr(entry, "metadata", None) or {}
        else:
            role = str(entry.get("role") or "")
            content = str(entry.get("content") or "")
            meta = entry.get("metadata") or {}
        role = role.lower().strip()
        if role not in {"user", "assistant", "system"}:
            continue
        content = content.strip()
        if not content:
            continue
        if role == "assistant" and isinstance(meta, dict) and meta.get("error"):
            continue
        if len(content) > _MAX_TURN_CHARS:
            content = content[: _MAX_TURN_CHARS - 1] + "…"
        normalized.append({"role": role, "content": content})

    if len(normalized) > _MAX_HISTORY_TURNS:
        normalized = normalized[-_MAX_HISTORY_TURNS:]

    # Char-budget trim from the oldest end so the most recent context wins.
    total = sum(len(m["content"]) for m in normalized)
    while normalized and total > _MAX_TOTAL_HISTORY_CHARS:
        total -= len(normalized[0]["content"])
        normalized.pop(0)
    return normalized


def _llm_config() -> tuple[str, str, str]:
    key = (os.getenv("CONSOLE_CHAT_LLM_KEY") or os.getenv("MODEL_AGENT_API_KEY") or "").strip()
    if key in {"local-dev-placeholder", "local-dev"}:
        key = ""
    base = (
        os.getenv("CONSOLE_CHAT_LLM_BASE_URL") or os.getenv("MODEL_AGENT_API_BASE") or "https://api.openai.com/v1"
    ).rstrip("/")
    model = os.getenv("CONSOLE_CHAT_LLM_MODEL") or os.getenv("MODEL_AGENT_NAME") or "gpt-4o-mini"
    return key, base, model


async def _llm_chat(
    *,
    messages: list[dict[str, str]] | None = None,
    llm_key: str,
    llm_base: str,
    llm_model: str,
    # @deprecated — legacy callers still pass `prompt` (+ optional
    # `history`); kept for the deprecated `/api/chat/send` shape and
    # external scripts. If `messages` is provided it wins.
    prompt: str = "",
    history: list[dict[str, str]] | None = None,
) -> str:
    if messages is None:
        messages = list(history or [])
        if prompt:
            messages.append({"role": "user", "content": prompt})
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                f"{llm_base}/chat/completions",
                headers={"Authorization": f"Bearer {llm_key}", "Content-Type": "application/json"},
                json={
                    "model": llm_model,
                    "messages": messages,
                },
            )
    except Exception as exc:
        logger.warning(
            "event=llm_chat.network_failed model=%s base=%s err_class=%s err=%s",
            llm_model,
            llm_base,
            exc.__class__.__name__,
            str(exc)[:200],
        )
        return ""
    if response.status_code >= 400:
        logger.warning(
            "event=llm_chat.http_error status=%s model=%s base=%s body=%s",
            response.status_code,
            llm_model,
            llm_base,
            _scrub_body(response.text, (llm_key,)),
        )
        return ""
    try:
        payload = response.json()
    except Exception as exc:
        logger.warning(
            "event=llm_chat.non_json model=%s base=%s err=%s",
            llm_model,
            llm_base,
            exc,
        )
        return ""
    usage = payload.get("usage") if isinstance(payload, dict) else {}
    if isinstance(usage, dict):
        get_observability().record_llm_usage(
            provider="openai-compatible",
            model=llm_model,
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
        )
    content = ((payload.get("choices") or [{}])[0].get("message", {}).get("content", "")).strip()
    if not content:
        logger.info("event=llm_chat.empty_content model=%s", llm_model)
    return content


# Default headroom for a single LLM completion. Set high enough that
# typical "write me 5000-字 ..." requests finish in one round without
# hitting `finish_reason="length"` and forcing an awkward auto-continue.
# 16384 covers ~12k Chinese chars / ~10k English words — well over what
# any reasonable single-message answer needs. Models with smaller hard
# caps (e.g. some 4k-only deployments) will clamp it down themselves.
# Override via env when a tenant configures a model with a different
# ceiling. Set to 0 (or any non-positive) to omit the cap entirely.
_DEFAULT_MAX_TOKENS = 16384


def _resolve_max_tokens() -> int:
    raw = (os.getenv("CONSOLE_CHAT_MAX_TOKENS") or "").strip()
    if not raw:
        return _DEFAULT_MAX_TOKENS
    try:
        return int(raw)
    except ValueError:
        logger.warning("event=llm_chat_stream.bad_max_tokens raw=%s falling_back=%d", raw, _DEFAULT_MAX_TOKENS)
        return _DEFAULT_MAX_TOKENS


async def _llm_chat_stream(
    *,
    messages: list[dict[str, str]],
    llm_key: str,
    llm_base: str,
    llm_model: str,
    timeout_seconds: float = 180.0,
    max_tokens: int | None = None,
):
    """Async generator that yields content deltas from an OpenAI-compatible
    `chat/completions` streaming endpoint.

    Yields `(piece, finish_reason)` tuples:
      * `piece` — non-empty content delta string from `choices[0].delta.content`,
        or the empty string when the chunk only carries control info.
      * `finish_reason` — `None` for every chunk except the very last
        (when present in the OpenAI envelope). On the last chunk it's
        usually `"stop"` (natural end) or `"length"` (max_tokens hit).
        Callers should rely on this to decide whether to auto-continue.

    `max_tokens` defaults to `_DEFAULT_MAX_TOKENS` (16384) so long-form
    generation (5000-字 essay, code walkthrough, ...) finishes in one
    round. Set explicitly (or via `CONSOLE_CHAT_MAX_TOKENS`) when a
    model has a different ceiling.

    Silently terminates on any error (network, http status, malformed
    payload); callers should treat an empty yield trail as "LLM call
    failed" and surface their own fallback.
    """
    effective_max_tokens = max_tokens if max_tokens is not None else _resolve_max_tokens()
    body: dict[str, Any] = {"model": llm_model, "messages": messages, "stream": True}
    if effective_max_tokens and effective_max_tokens > 0:
        body["max_tokens"] = effective_max_tokens
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds, connect=15.0)) as client:
            async with client.stream(
                "POST",
                f"{llm_base}/chat/completions",
                headers={
                    "Authorization": f"Bearer {llm_key}",
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                },
                json=body,
            ) as response:
                if response.status_code >= 400:
                    error_body = await response.aread()
                    logger.warning(
                        "event=llm_chat_stream.http_error status=%s model=%s body=%s",
                        response.status_code,
                        llm_model,
                        _scrub_body(error_body.decode("utf-8", errors="replace"), (llm_key,)),
                    )
                    return
                async for raw_line in response.aiter_lines():
                    line = raw_line.strip()
                    if not line or line.startswith(":"):
                        continue
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except Exception:
                        continue
                    choice = (chunk.get("choices") or [{}])[0]
                    delta = choice.get("delta") or {}
                    piece = delta.get("content") or ""
                    finish_reason = choice.get("finish_reason")
                    if piece or finish_reason:
                        yield piece, finish_reason
    except Exception as exc:
        # All failure modes funnel here: ReadTimeout, ConnectError, etc.
        # Same shape as `_llm_chat`'s `network_failed` event so log
        # consumers can pivot off a single key.
        logger.warning(
            "event=llm_chat_stream.network_failed model=%s base=%s err_class=%s err=%s",
            llm_model,
            llm_base,
            exc.__class__.__name__,
            str(exc)[:200],
        )
        return


async def _llm_synthesize(
    *,
    prompt: str,
    citations: list[dict[str, Any]],
    llm_key: str,
    llm_base: str,
    llm_model: str,
    history_messages: list[dict[str, str]] | None = None,
) -> str:
    # Cap to keep token budget bounded + simple deterministic numbering.
    cited = citations[:8]
    chunks_text = "\n\n".join(
        f"[{i + 1}] (file_id={c.get('file_id') or c.get('source_id', '')[:8]} "
        f"page={c.get('page', '?')}) "
        f"{(c.get('snippet') or '')[:600]}"
        for i, c in enumerate(cited)
    )
    system = (
        "你是企业助手。只能基于「证据片段」作答；如果证据不足，直接说不知道，"
        "禁止编造数字、日期、条款。引用证据时用 [1] / [2] / ... 与段号对应。"
        "之前的对话历史可以帮助你理解指代和追问，但答案的事实必须来自本轮证据片段，"
        "不要把历史回答里出现过的数字/日期当作证据。回答用中文，简洁但完整。"
        "对于含数字、日期、金额、条款名的句子必须紧跟 [N] 标注来源；"
        "若证据片段不足以支持某一事实，明确写「基于现有材料无法回答这一点」，"
        "不要绕开、不要编造、不要用模糊措辞代替缺失证据。"
    )
    user_msg = f"用户问题：{prompt}\n\n" f"证据片段（按编号引用）：\n{chunks_text}\n\n" f"请基于上述证据作答。"
    # Citation-discipline system goes first; then prior turns (history
    # may already contain a checkpoint system message from
    # SessionContextManager); finally the citation-wrapped user turn.
    messages: list[dict[str, str]] = [{"role": "system", "content": system}]
    messages.extend(history_messages or [])
    messages.append({"role": "user", "content": user_msg})
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                f"{llm_base}/chat/completions",
                headers={"Authorization": f"Bearer {llm_key}", "Content-Type": "application/json"},
                json={
                    "model": llm_model,
                    "messages": messages,
                },
            )
    except Exception as exc:
        # Synthesis failure is THE most common reason adapter answers
        # render as raw `_render_citations_summary` dumps — surfacing
        # the reason here is what lets users debug the fallback path
        # without having to enable DEBUG.
        logger.warning(
            "event=llm_synthesize.network_failed model=%s base=%s " "citation_count=%d err_class=%s err=%s",
            llm_model,
            llm_base,
            len(cited),
            exc.__class__.__name__,
            str(exc)[:200],
        )
        return ""
    if response.status_code >= 400:
        logger.warning(
            "event=llm_synthesize.http_error status=%s model=%s base=%s " "citation_count=%d body=%s",
            response.status_code,
            llm_model,
            llm_base,
            len(cited),
            _scrub_body(response.text, (llm_key,)),
        )
        return ""
    try:
        payload = response.json()
    except Exception as exc:
        logger.warning(
            "event=llm_synthesize.non_json model=%s base=%s err=%s",
            llm_model,
            llm_base,
            exc,
        )
        return ""
    usage = payload.get("usage") if isinstance(payload, dict) else {}
    if isinstance(usage, dict):
        get_observability().record_llm_usage(
            provider="openai-compatible",
            model=llm_model,
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
        )
    content = ((payload.get("choices") or [{}])[0].get("message", {}).get("content", "")).strip()
    if not content:
        # 2xx with empty completion — usually a model that didn't follow
        # the instruction format or returned only whitespace. Caller
        # falls back to raw `_render_citations_summary`.
        logger.info(
            "event=llm_synthesize.empty_content model=%s citation_count=%d",
            llm_model,
            len(cited),
        )
    return content


__all__ = ["ChatOrchestrator", "ChatTurn"]
