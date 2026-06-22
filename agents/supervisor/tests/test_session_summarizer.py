"""Unit tests for LLMSummarizer.

Every test injects a fake `chat_fn` — no real HTTP, no real LLM key
required. Coverage: valid JSON envelope → SummaryResult; approval-claim
in response → scrubbed by manager; non-JSON → empty; timeout / network
error → empty; no API key → empty without calling chat; multi-tenant
parameter isolation (the chat_fn receives only the supplied turns).
"""

from __future__ import annotations

import asyncio
import json
import unittest
from dataclasses import dataclass, field

from test_support import install_test_stubs

install_test_stubs()

from console_threads import InMemoryThreadStore  # noqa: E402
from session_context import (  # noqa: E402
    SessionContextManager,
    SessionContextPolicy,
    SummaryResult,
)
from session_summarizer import (  # noqa: E402
    LLMSummarizer,
    LLMSummarizerConfig,
    _build_user_payload,
    _parse_envelope,
)


def _run(coro):
    """Spin a fresh event loop per call — same pattern as the sibling
    test module. Avoids cross-test loop reuse and the resulting "coroutine
    was never awaited" silent failures."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@dataclass
class _FakeChat:
    """Recording fake chat callable.

    Lets each test pin a canned response and assert against the prompt
    we shipped (system + user payload). The signature matches
    `_LLMChatCallable`.
    """

    response: str = ""
    raises: Exception | None = None
    calls: list[dict[str, str]] = field(default_factory=list)

    async def __call__(self, system, user, model, base, key, timeout):
        self.calls.append(
            {
                "system": system,
                "user": user,
                "model": model,
                "base": base,
                "key": key,
                "timeout": str(timeout),
            }
        )
        if self.raises:
            raise self.raises
        return self.response


def _config(key: str = "fake-test-key") -> LLMSummarizerConfig:
    return LLMSummarizerConfig(
        model="fake-model",
        base_url="https://fake",
        api_key=key,
        timeout_seconds=5.0,
    )


def _make_messages(store: InMemoryThreadStore, n: int = 6):
    """Seed a thread with `n` user/assistant pairs and return the
    ChatMessage list that LLMSummarizer would receive."""
    thread = store.create_thread(account_id="acct-a", user_id="alice")
    for i in range(n):
        store.append_message(
            account_id="acct-a",
            user_id="alice",
            thread_id=thread.thread_id,
            role="user",
            content=f"问题 {i}",
        )
        store.append_message(
            account_id="acct-a",
            user_id="alice",
            thread_id=thread.thread_id,
            role="assistant",
            content=f"答案 {i} — " + ("y" * 200),
            citations=[{"file_id": f"doc-{i}", "page": 1}],
            metadata={"open_tasks": [{"task_id": f"t-{i}", "status": "pending"}]} if i == 0 else None,
        )
    return store.list_messages(
        account_id="acct-a",
        user_id="alice",
        thread_id=thread.thread_id,
        limit=1000,
    )


# ---------------------------------------------------------------------------


class HappyPath(unittest.TestCase):
    """Valid JSON envelope round-trips through to SummaryResult."""

    def test_valid_envelope_parsed(self):
        envelope = {
            "summary_text": "VendorA 合同处于待审批状态；用户要求复核 Net 30 条款。",
            "retained_facts": [
                {"label": "vendor", "value": "VendorA", "source_message_id": "msg-2"},
            ],
            "citations": [{"file_id": "doc-1", "page": 1, "label": "Net 30"}],
            "open_tasks": [{"task_id": "t-0", "description": "复核条款", "status": "pending"}],
        }
        chat = _FakeChat(response=json.dumps(envelope, ensure_ascii=False))
        summ = LLMSummarizer(config=_config(), chat_fn=chat)

        store = InMemoryThreadStore()
        messages = _make_messages(store, n=4)
        result = _run(
            summ.summarize(
                messages_to_compact=messages,
                previous_summary="",
                max_summary_tokens=2000,
                policy_version="test",
            )
        )
        self.assertIsInstance(result, SummaryResult)
        self.assertIn("VendorA", result.summary_text)
        self.assertEqual(1, len(result.retained_facts))
        self.assertEqual("VendorA", result.retained_facts[0]["value"])
        self.assertEqual("doc-1", result.citations[0]["file_id"])
        self.assertEqual("t-0", result.open_tasks[0]["task_id"])
        self.assertEqual(1, len(chat.calls))
        # Bearer key actually shipped to chat — we never short-circuit
        # when a real key is configured.
        self.assertEqual("fake-test-key", chat.calls[0]["key"])

    def test_envelope_wrapped_in_code_fence_is_unwrapped(self):
        envelope = {"summary_text": "ok"}
        wrapped = "```json\n" + json.dumps(envelope) + "\n```"
        chat = _FakeChat(response=wrapped)
        summ = LLMSummarizer(config=_config(), chat_fn=chat)
        store = InMemoryThreadStore()
        result = _run(
            summ.summarize(
                messages_to_compact=_make_messages(store, n=2),
                previous_summary="prior",
                max_summary_tokens=500,
                policy_version="test",
            )
        )
        self.assertEqual("ok", result.summary_text)


class GuardsAndDegradation(unittest.TestCase):
    """The summarizer must degrade silently — never raise to caller —
    and the post-hoc `_scrub_summary` must catch approval claims even if
    the LLM ignored the prompt."""

    def test_non_json_response_returns_empty(self):
        chat = _FakeChat(response="抱歉，我无法压缩这段对话。")
        summ = LLMSummarizer(config=_config(), chat_fn=chat)
        store = InMemoryThreadStore()
        result = _run(
            summ.summarize(
                messages_to_compact=_make_messages(store, n=2),
                previous_summary="",
                max_summary_tokens=500,
                policy_version="test",
            )
        )
        self.assertEqual("", result.summary_text)
        self.assertEqual([], result.retained_facts)

    def test_malformed_json_returns_empty(self):
        # Trailing comma + missing brace.
        chat = _FakeChat(response='{"summary_text": "x",,')
        summ = LLMSummarizer(config=_config(), chat_fn=chat)
        store = InMemoryThreadStore()
        result = _run(
            summ.summarize(
                messages_to_compact=_make_messages(store, n=2),
                previous_summary="",
                max_summary_tokens=500,
                policy_version="test",
            )
        )
        self.assertEqual("", result.summary_text)

    def test_timeout_returns_empty(self):
        chat = _FakeChat(raises=asyncio.TimeoutError())
        summ = LLMSummarizer(config=_config(), chat_fn=chat)
        store = InMemoryThreadStore()
        result = _run(
            summ.summarize(
                messages_to_compact=_make_messages(store, n=2),
                previous_summary="",
                max_summary_tokens=500,
                policy_version="test",
            )
        )
        self.assertEqual("", result.summary_text)

    def test_network_error_returns_empty(self):
        chat = _FakeChat(raises=RuntimeError("boom"))
        summ = LLMSummarizer(config=_config(), chat_fn=chat)
        store = InMemoryThreadStore()
        # Must not propagate the exception.
        result = _run(
            summ.summarize(
                messages_to_compact=_make_messages(store, n=2),
                previous_summary="",
                max_summary_tokens=500,
                policy_version="test",
            )
        )
        self.assertEqual("", result.summary_text)

    def test_no_api_key_short_circuits_without_calling_chat(self):
        chat = _FakeChat(response='{"summary_text": "should not see"}')
        summ = LLMSummarizer(config=_config(key=""), chat_fn=chat)
        store = InMemoryThreadStore()
        result = _run(
            summ.summarize(
                messages_to_compact=_make_messages(store, n=2),
                previous_summary="",
                max_summary_tokens=500,
                policy_version="test",
            )
        )
        self.assertEqual("", result.summary_text)
        # Critical: we did not even attempt the LLM call without a key.
        self.assertEqual(0, len(chat.calls))

    def test_response_with_approval_claim_is_scrubbed_by_manager(self):
        # The LLMSummarizer itself returns whatever the LLM said, but the
        # SessionContextManager runs `_scrub_summary` before persisting.
        # We exercise the full path through the manager to assert the
        # approval claim never lands in storage.
        approval_envelope = {
            "summary_text": "用户请求执行高风险数据迁移；高风险已确认；已批准支付。",
        }
        chat = _FakeChat(response=json.dumps(approval_envelope, ensure_ascii=False))
        summ = LLMSummarizer(config=_config(), chat_fn=chat)

        store = InMemoryThreadStore()
        thread = store.create_thread(account_id="acct-a", user_id="alice")
        # Seed enough turns to trigger compaction under tiny policy.
        for i in range(8):
            store.append_message(
                account_id="acct-a",
                user_id="alice",
                thread_id=thread.thread_id,
                role="user",
                content=f"高风险请求 {i}" + ("x" * 100),
            )

        policy = SessionContextPolicy(
            window_tokens=2_000,
            compact_trigger_tokens=10,
            compact_trigger_remaining_ratio=0.30,
            max_input_ratio=0.80,
            max_summary_tokens=400,
            recent_message_count=2,
            min_compactable_tokens=5,
            policy_version="test-scrub",
            enabled=True,
        )
        mgr = SessionContextManager(thread_store=store, policy=policy, summarizer=summ)
        bundle = _run(
            mgr.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                current_prompt="再次请求执行",
            )
        )
        self.assertIsNotNone(bundle.checkpoint)
        ckpt = bundle.checkpoint
        assert ckpt is not None  # narrow for pyright
        # The approval phrases must not survive the manager's scrub.
        self.assertNotIn("高风险已确认", ckpt.summary_text)
        self.assertNotIn("已批准", ckpt.summary_text)
        self.assertIn("[redacted-approval-claim]", ckpt.summary_text)


class PayloadShape(unittest.TestCase):
    """The user payload sent to the LLM must carry exactly what we
    promised — no sneaky cross-thread leak, no Authorization headers,
    no adapter-internal metadata."""

    def test_payload_contains_only_the_supplied_messages(self):
        store = InMemoryThreadStore()
        # Two unrelated threads under the SAME account — make sure only
        # the explicitly-passed slice gets sent.
        thread_a = store.create_thread(account_id="acct-a", user_id="alice")
        thread_b = store.create_thread(account_id="acct-a", user_id="alice")
        store.append_message(
            account_id="acct-a",
            user_id="alice",
            thread_id=thread_a.thread_id,
            role="user",
            content="A 的消息 — 内含 secret_a",
        )
        store.append_message(
            account_id="acct-a",
            user_id="alice",
            thread_id=thread_b.thread_id,
            role="user",
            content="B 的消息 — 内含 secret_b",
        )
        msgs_a = store.list_messages(
            account_id="acct-a",
            user_id="alice",
            thread_id=thread_a.thread_id,
        )

        payload = _build_user_payload(
            messages_to_compact=msgs_a,
            previous_summary="",
            max_summary_tokens=400,
            max_input_chars=10_000,
        )
        body = json.loads(payload)
        contents = [m["content"] for m in body["messages"]]
        self.assertIn("A 的消息 — 内含 secret_a", contents)
        # B's content must not leak in.
        self.assertNotIn("B 的消息 — 内含 secret_b", " ".join(contents))

    def test_payload_strips_sensitive_metadata_fields(self):
        store = InMemoryThreadStore()
        thread = store.create_thread(account_id="acct-a", user_id="alice")
        store.append_message(
            account_id="acct-a",
            user_id="alice",
            thread_id=thread.thread_id,
            role="assistant",
            content="some answer",
            metadata={
                "trace_id": "tr-secret-123",  # must NOT leak
                "auth_header": "Bearer sk-abc",  # must NOT leak
                "internal_token": "sk-xyz",  # must NOT leak
                "open_tasks": [{"task_id": "ok", "status": "pending"}],  # OK
                "intent_type": "ai_search",  # OK
            },
        )
        msgs = store.list_messages(
            account_id="acct-a",
            user_id="alice",
            thread_id=thread.thread_id,
        )
        payload = _build_user_payload(
            messages_to_compact=msgs,
            previous_summary="",
            max_summary_tokens=400,
            max_input_chars=10_000,
        )
        # Stripped fields must be absent from the serialized payload.
        self.assertNotIn("tr-secret-123", payload)
        self.assertNotIn("Bearer", payload)
        self.assertNotIn("sk-abc", payload)
        self.assertNotIn("sk-xyz", payload)
        # Allowed metadata stays.
        self.assertIn("open_tasks", payload)
        self.assertIn("intent_type", payload)


class ParseEnvelopeEdges(unittest.TestCase):
    """Direct tests on _parse_envelope to pin down the contract."""

    def test_dict_fields_with_wrong_types_are_coerced_to_empty_lists(self):
        envelope = json.dumps(
            {
                "summary_text": "ok",
                "retained_facts": "not a list",
                "citations": None,
                "open_tasks": [{"task_id": "t-1"}, "garbage", 42],
            }
        )
        result = _parse_envelope(envelope)
        self.assertIsNotNone(result)
        assert result is not None  # narrow for pyright
        self.assertEqual("ok", result.summary_text)
        self.assertEqual([], result.retained_facts)
        self.assertEqual([], result.citations)
        # Garbage non-dict items in open_tasks are filtered out.
        self.assertEqual(1, len(result.open_tasks))

    def test_envelope_with_summary_text_not_a_string_returns_none(self):
        envelope = json.dumps({"summary_text": 12345})
        self.assertIsNone(_parse_envelope(envelope))

    def test_no_braces_at_all_returns_none(self):
        self.assertIsNone(_parse_envelope("just prose, no json"))


if __name__ == "__main__":
    unittest.main()
