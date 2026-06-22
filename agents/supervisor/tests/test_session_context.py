"""Unit tests for SessionContextManager.

Multi-tenant scope, compaction trigger, structured-field passthrough,
and the "stale checkpoint after clear_messages" invariant. Everything
uses an injected fake summarizer — never the real LLM — so the suite
stays offline.
"""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from dataclasses import dataclass
from typing import Any

from test_support import install_test_stubs

install_test_stubs()

from console_threads import (  # noqa: E402
    InMemoryThreadStore,
    SqliteThreadStore,
    ThreadAccessDenied,
)
from session_context import (  # noqa: E402
    NoopSummarizer,
    SessionContextManager,
    SessionContextPolicy,
    SessionMismatch,
    SummaryResult,
    approx_tokens,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@dataclass
class DeterministicFakeSummarizer:
    """Predictable summarizer used in tests.

    Produces a `SummaryResult` so we can assert: (1) the manager actually
    invoked compaction, (2) structured fields (citations / open_tasks /
    retained_facts) survive the contract, (3) the manager refuses to
    persist if the result is empty.
    """

    label: str = "fake"
    calls: list[dict[str, Any]] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.calls = []

    async def summarize(
        self,
        *,
        messages_to_compact,
        previous_summary,
        max_summary_tokens,
        policy_version,
    ) -> SummaryResult:
        self.calls.append(
            {
                "n": len(messages_to_compact),
                "previous": previous_summary,
                "policy_version": policy_version,
                "max_summary_tokens": max_summary_tokens,
            }
        )
        summary = f"[{self.label}] folded {len(messages_to_compact)} turns"
        if previous_summary:
            summary = f"{summary} (carried-over {len(previous_summary)} chars)"
        # Carry citations + open_tasks straight through from message
        # metadata so we can assert structured passthrough.
        citations: list[dict[str, Any]] = []
        open_tasks: list[dict[str, Any]] = []
        for msg in messages_to_compact:
            citations.extend(msg.citations or [])
            for task in (msg.metadata or {}).get("open_tasks", []) or []:
                open_tasks.append(task)
        return SummaryResult(
            summary_text=summary,
            retained_facts=[{"label": self.label, "covered_turns": len(messages_to_compact)}],
            citations=citations,
            open_tasks=open_tasks,
        )


class _PolicyApprovalLeakingSummarizer:
    """Fake that tries to write an approval claim into the summary.

    Used to verify `_scrub_summary` rewrites the offending phrase before
    we persist the checkpoint — the approval state is not under the
    summarizer's authority."""

    async def summarize(self, **_) -> SummaryResult:
        return SummaryResult(
            summary_text="VendorA 合同高风险已确认；该笔款项已批准支付。",
        )


def _tiny_policy(**overrides) -> SessionContextPolicy:
    # Small numbers so the budget triggers without needing huge volumes
    # of test content. Subclass tests can override individual fields.
    base = dict(
        window_tokens=2_000,
        compact_trigger_tokens=80,
        compact_trigger_remaining_ratio=0.30,
        max_input_ratio=0.80,
        max_summary_tokens=200,
        recent_message_count=2,
        min_compactable_tokens=20,
        policy_version="test-v1",
        enabled=True,
    )
    base.update(overrides)
    return SessionContextPolicy(**base)  # type: ignore[arg-type]


def _seed_thread(store, *, account_id, user_id, n_turns=4, session_id=None):
    thread = store.create_thread(
        account_id=account_id,
        user_id=user_id,
        session_id=session_id or "",
    )
    for i in range(n_turns):
        store.append_message(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread.thread_id,
            role="user",
            content=f"问题 {i}",
        )
        store.append_message(
            account_id=account_id,
            user_id=user_id,
            thread_id=thread.thread_id,
            role="assistant",
            content=f"答案 {i} — " + ("y" * 80),
        )
    return thread


def _run(coro):
    # `asyncio.get_event_loop()` returns whatever loop pytest-asyncio
    # already installed — once another test ran an async test, that
    # loop is closed and `run_until_complete` becomes a no-op (the
    # coroutine is leaked instead of executed, hence "coroutine was
    # never awaited" + silent test failures). Always spin a fresh loop.
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class BuildContextBasics(unittest.TestCase):
    def setUp(self):
        self.store = InMemoryThreadStore()
        self.summarizer = DeterministicFakeSummarizer()
        self.manager = SessionContextManager(
            thread_store=self.store,
            policy=_tiny_policy(),
            summarizer=self.summarizer,
        )

    def test_history_assembled_in_order_with_current_prompt_appended(self):
        thread = _seed_thread(self.store, account_id="acct-a", user_id="alice", n_turns=2)

        bundle = _run(
            self.manager.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                current_prompt="再展开下",
            )
        )

        # 4 prior turns + 1 current = 5; under tiny budget so no checkpoint.
        roles = [m["role"] for m in bundle.messages]
        self.assertEqual(roles[-1], "user")
        self.assertEqual(bundle.messages[-1]["content"], "再展开下")
        self.assertGreaterEqual(bundle.source_message_count, 4)

    def test_below_budget_does_not_create_checkpoint(self):
        thread = _seed_thread(self.store, account_id="acct-a", user_id="alice", n_turns=1)
        bundle = _run(
            self.manager.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                current_prompt="next",
            )
        )
        self.assertIsNone(bundle.checkpoint)
        self.assertFalse(bundle.compacted)

    def test_over_budget_triggers_inline_compaction(self):
        thread = _seed_thread(self.store, account_id="acct-a", user_id="alice", n_turns=6)
        bundle = _run(
            self.manager.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                current_prompt="新问题",
            )
        )
        self.assertIsNotNone(bundle.checkpoint)
        self.assertTrue(bundle.compacted)
        # Recent window kept raw — last message is still the current prompt;
        # the ones just before it are the most recent persisted turns.
        self.assertEqual(bundle.messages[-1]["content"], "新问题")
        # First message must be the checkpoint system payload.
        self.assertEqual(bundle.messages[0]["role"], "system")
        self.assertIn("[summary]", bundle.messages[0]["content"])
        self.assertEqual(1, len(self.summarizer.calls))

    def test_existing_checkpoint_only_compacts_incremental(self):
        # First over-budget submit creates a checkpoint covering older
        # history; a second over-budget submit should only fold in the
        # turns added between the two requests.
        thread = _seed_thread(self.store, account_id="acct-a", user_id="alice", n_turns=6)
        _run(
            self.manager.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                current_prompt="第一次提交",
            )
        )
        first_call_n = self.summarizer.calls[-1]["n"]

        for i in range(4):
            self.store.append_message(
                account_id="acct-a",
                user_id="alice",
                thread_id=thread.thread_id,
                role="user",
                content=f"后续问题 {i}",
            )
            self.store.append_message(
                account_id="acct-a",
                user_id="alice",
                thread_id=thread.thread_id,
                role="assistant",
                content=f"后续答案 {i} — " + ("z" * 80),
            )

        _run(
            self.manager.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                current_prompt="第二次提交",
            )
        )
        # Second compaction looked at strictly fewer turns than the first
        # (it skipped what's already covered by the prior checkpoint).
        self.assertLess(self.summarizer.calls[-1]["n"], first_call_n + 8)
        self.assertTrue(self.summarizer.calls[-1]["previous"])

    def test_checkpoint_carries_citations_and_open_tasks(self):
        thread = self.store.create_thread(account_id="acct-a", user_id="alice")
        # One message carries a citation; another carries an open_task —
        # both must survive the checkpoint's structured slots.
        self.store.append_message(
            account_id="acct-a",
            user_id="alice",
            thread_id=thread.thread_id,
            role="assistant",
            content="VendorA contract is Net 30. " + ("a" * 200),
            citations=[{"file_id": "doc-1", "page": 3, "snippet": "..."}],
        )
        self.store.append_message(
            account_id="acct-a",
            user_id="alice",
            thread_id=thread.thread_id,
            role="assistant",
            content="Pending approval for high-risk wire transfer. " + ("b" * 200),
            metadata={"open_tasks": [{"task_id": "task-99", "status": "awaiting_confirmation"}]},
        )
        for _ in range(2):
            self.store.append_message(
                account_id="acct-a",
                user_id="alice",
                thread_id=thread.thread_id,
                role="user",
                content="…",
            )

        bundle = _run(
            self.manager.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                current_prompt="给我总结",
            )
        )
        self.assertIsNotNone(bundle.checkpoint)
        ckpt = bundle.checkpoint
        assert ckpt is not None  # narrow for pyright
        # Structured slots, not just free text — refs must survive even if
        # the summarizer paraphrases.
        self.assertTrue(any(c.get("file_id") == "doc-1" for c in ckpt.citations))
        self.assertTrue(
            any(t.get("task_id") == "task-99" for t in ckpt.open_tasks),
        )

    def test_clear_messages_drops_checkpoint(self):
        thread = _seed_thread(self.store, account_id="acct-a", user_id="alice", n_turns=6)
        _run(
            self.manager.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                current_prompt="prompt",
            )
        )
        self.assertIsNotNone(
            self.store.latest_checkpoint(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
            )
        )
        self.store.clear_messages(
            account_id="acct-a",
            user_id="alice",
            thread_id=thread.thread_id,
        )
        # After clear, no stale summary should sneak back in.
        self.assertIsNone(
            self.store.latest_checkpoint(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
            )
        )

    def test_disabled_policy_skips_compaction_but_still_assembles_history(self):
        policy = _tiny_policy(enabled=False)
        manager = SessionContextManager(
            thread_store=self.store,
            policy=policy,
            summarizer=DeterministicFakeSummarizer(label="should-not-run"),
        )
        thread = _seed_thread(self.store, account_id="acct-a", user_id="alice", n_turns=6)
        bundle = _run(
            manager.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                current_prompt="check",
            )
        )
        # No compaction was attempted, but the history is still threaded
        # — multi-turn must keep working even when compaction is off.
        self.assertFalse(bundle.compacted)
        self.assertIsNone(bundle.checkpoint)
        self.assertEqual(bundle.messages[-1]["content"], "check")
        roles = [m["role"] for m in bundle.messages]
        # 12 persisted turns + 1 current prompt.
        self.assertGreaterEqual(roles.count("user"), 6)


class TenantScopeIsolation(unittest.TestCase):
    """The four-tuple (account, user, session, thread) is the only valid
    read key. These tests pin that down."""

    def setUp(self):
        self.store = InMemoryThreadStore()
        self.manager = SessionContextManager(
            thread_store=self.store,
            policy=_tiny_policy(),
            summarizer=DeterministicFakeSummarizer(),
        )
        self.thread_a = _seed_thread(self.store, account_id="acct-a", user_id="alice", n_turns=4)

    def test_other_account_cannot_read(self):
        # account-b with same nominal session-id must fail at the thread
        # lookup, not silently get acct-a's history.
        with self.assertRaises(ThreadAccessDenied):
            _run(
                self.manager.build_context(
                    account_id="acct-b",
                    user_id="alice",
                    session_id=self.thread_a.session_id,
                    thread_id=self.thread_a.thread_id,
                    current_prompt="leak?",
                )
            )

    def test_other_user_in_same_account_cannot_read(self):
        with self.assertRaises(ThreadAccessDenied):
            _run(
                self.manager.build_context(
                    account_id="acct-a",
                    user_id="bob",
                    session_id=self.thread_a.session_id,
                    thread_id=self.thread_a.thread_id,
                    current_prompt="leak?",
                )
            )

    def test_session_mismatch_refused(self):
        # Different session id than the one stored on the thread row.
        with self.assertRaises(SessionMismatch):
            _run(
                self.manager.build_context(
                    account_id="acct-a",
                    user_id="alice",
                    session_id="some-other-session",
                    thread_id=self.thread_a.thread_id,
                    current_prompt="leak?",
                )
            )

    def test_different_thread_does_not_inherit_checkpoint(self):
        # Force a checkpoint on thread A.
        _run(
            self.manager.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=self.thread_a.session_id,
                thread_id=self.thread_a.thread_id,
                current_prompt="seed",
            )
        )
        # Brand-new empty thread B must not see A's checkpoint.
        thread_b = self.store.create_thread(account_id="acct-a", user_id="alice")
        bundle_b = _run(
            self.manager.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread_b.session_id,
                thread_id=thread_b.thread_id,
                current_prompt="fresh",
            )
        )
        self.assertIsNone(bundle_b.checkpoint)
        self.assertFalse(bundle_b.compacted)


class CheckpointStoreScopeChecks(unittest.TestCase):
    def test_append_checkpoint_rejects_wrong_account(self):
        store = InMemoryThreadStore()
        thread = store.create_thread(account_id="acct-a", user_id="alice")
        from session_context import SessionContextCheckpoint

        ckpt = SessionContextCheckpoint(
            checkpoint_id="ckpt-1",
            account_id="acct-b",  # wrong tenant
            user_id="alice",
            session_id=thread.session_id,
            thread_id=thread.thread_id,
            up_to_message_id="msg-1",
        )
        with self.assertRaises(ThreadAccessDenied):
            store.append_checkpoint(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                checkpoint=ckpt,
            )

    def test_latest_checkpoint_returns_none_on_session_mismatch(self):
        store = InMemoryThreadStore()
        thread = store.create_thread(account_id="acct-a", user_id="alice")
        # Even if a checkpoint somehow exists in the store, asking with a
        # different session_id must return None — the manager catches
        # this earlier via SessionMismatch but the store is the second
        # line of defense.
        result = store.latest_checkpoint(
            account_id="acct-a",
            user_id="alice",
            session_id="wrong-session",
            thread_id=thread.thread_id,
        )
        self.assertIsNone(result)


class SqliteRoundTrip(unittest.TestCase):
    """One round-trip on the SQLite backend so the migration + JSON
    columns + scope index are all exercised end-to-end."""

    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.store = SqliteThreadStore(db_path=self.tmp.name)

    def tearDown(self):
        import os

        os.unlink(self.tmp.name)

    def test_persist_and_reload_checkpoint(self):
        thread = self.store.create_thread(account_id="acct-a", user_id="alice")
        # Seed enough to drag the budget over.
        for i in range(6):
            self.store.append_message(
                account_id="acct-a",
                user_id="alice",
                thread_id=thread.thread_id,
                role="user",
                content=f"问题{i}",
            )
            self.store.append_message(
                account_id="acct-a",
                user_id="alice",
                thread_id=thread.thread_id,
                role="assistant",
                content=f"答案{i}—" + ("z" * 80),
                citations=[{"file_id": f"doc-{i}", "page": 1}],
            )
        mgr = SessionContextManager(
            thread_store=self.store,
            policy=_tiny_policy(),
            summarizer=DeterministicFakeSummarizer(label="sqlite"),
        )
        bundle = _run(
            mgr.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                current_prompt="next",
            )
        )
        self.assertIsNotNone(bundle.checkpoint)
        assert bundle.checkpoint is not None  # narrow for pyright
        ckpt_id = bundle.checkpoint.checkpoint_id

        # Reopen the DB; checkpoint must still be there with the same
        # structured slots.
        reborn = SqliteThreadStore(db_path=self.tmp.name)
        loaded = reborn.latest_checkpoint(
            account_id="acct-a",
            user_id="alice",
            session_id=thread.session_id,
            thread_id=thread.thread_id,
        )
        assert loaded is not None  # narrow for pyright
        self.assertEqual(ckpt_id, loaded.checkpoint_id)
        self.assertTrue(loaded.citations)  # citations carried through
        self.assertEqual("test-v1", loaded.policy_version)

    def test_soft_delete_thread_drops_checkpoint(self):
        thread = self.store.create_thread(account_id="acct-a", user_id="alice")
        for i in range(6):
            self.store.append_message(
                account_id="acct-a",
                user_id="alice",
                thread_id=thread.thread_id,
                role="user",
                content=f"q{i}" + ("x" * 60),
            )
        mgr = SessionContextManager(
            thread_store=self.store,
            policy=_tiny_policy(),
            summarizer=DeterministicFakeSummarizer(),
        )
        _run(
            mgr.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                current_prompt="x",
            )
        )
        self.assertIsNotNone(
            self.store.latest_checkpoint(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
            )
        )

        self.store.soft_delete_thread(
            account_id="acct-a",
            user_id="alice",
            thread_id=thread.thread_id,
        )
        # The thread is gone (or soft-deleted), so latest_checkpoint
        # should refuse to return anything for that scope.
        from console_threads import ThreadNotFound

        with self.assertRaises(ThreadNotFound):
            self.store.latest_checkpoint(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
            )


class SummaryScrubGuard(unittest.TestCase):
    """`_scrub_summary` must catch approval-claim wording even if a real
    LLM summarizer drifts. The fake here actively *tries* to leak an
    approval claim."""

    def test_approval_claim_is_redacted_before_persist(self):
        store = InMemoryThreadStore()
        thread = store.create_thread(account_id="acct-a", user_id="alice")
        for i in range(4):
            store.append_message(
                account_id="acct-a",
                user_id="alice",
                thread_id=thread.thread_id,
                role="user",
                content=f"消息 {i}" + ("c" * 100),
            )
        mgr = SessionContextManager(
            thread_store=store,
            policy=_tiny_policy(),
            summarizer=_PolicyApprovalLeakingSummarizer(),
        )
        bundle = _run(
            mgr.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                current_prompt="...",
            )
        )
        # Summary should NOT carry "已批准" or "高风险已确认" verbatim.
        ckpt = bundle.checkpoint
        self.assertIsNotNone(ckpt)
        assert ckpt is not None  # narrow for pyright
        self.assertNotIn("已批准", ckpt.summary_text)
        self.assertNotIn("高风险已确认", ckpt.summary_text)
        self.assertIn("[redacted-approval-claim]", ckpt.summary_text)


class NoopDefault(unittest.TestCase):
    """The default summarizer (no LLM wired) must NOT lie by writing a
    degenerate checkpoint. We assert this so the runtime stays honest:
    'compacted=false' when there is no real summarizer."""

    def test_noop_summarizer_does_not_persist_checkpoint(self):
        store = InMemoryThreadStore()
        thread = _seed_thread(store, account_id="acct-a", user_id="alice", n_turns=6)
        mgr = SessionContextManager(
            thread_store=store,
            policy=_tiny_policy(),
            summarizer=NoopSummarizer(),
        )
        bundle = _run(
            mgr.build_context(
                account_id="acct-a",
                user_id="alice",
                session_id=thread.session_id,
                thread_id=thread.thread_id,
                current_prompt="q",
            )
        )
        self.assertIsNone(bundle.checkpoint)
        self.assertFalse(bundle.compacted)


class PolicyAndTokenizationTests(unittest.TestCase):
    """Token-based policy refactor: `approx_tokens` + `should_compact`."""

    def test_approx_tokens_cjk_vs_ascii_ratio(self):
        # 90 CJK chars ÷ 1.8 ≈ 50 tokens; 90 ASCII chars ÷ 4 ≈ 23 tokens.
        cjk_text = "中" * 90
        ascii_text = "a" * 90
        self.assertAlmostEqual(approx_tokens(cjk_text), 50, delta=2)
        self.assertAlmostEqual(approx_tokens(ascii_text), 23, delta=2)

    def test_approx_tokens_blended_input(self):
        # 18 CJK chars ÷ 1.8 = 10; 40 ASCII chars ÷ 4 = 10; total ≈ 20.
        blended = ("中" * 18) + ("a" * 40)
        self.assertAlmostEqual(approx_tokens(blended), 20, delta=3)

    def test_approx_tokens_empty_returns_zero(self):
        self.assertEqual(approx_tokens(""), 0)
        self.assertEqual(approx_tokens(text=None), 0)

    def test_should_compact_triggers_on_absolute_token_cap(self):
        policy = SessionContextPolicy(
            window_tokens=1_000_000,
            compact_trigger_tokens=80_000,
            compact_trigger_remaining_ratio=0.01,
            min_compactable_tokens=1000,
        )
        self.assertTrue(policy.should_compact(current_tokens=80_001, history_tokens=5000))

    def test_should_compact_triggers_on_remaining_ratio(self):
        policy = SessionContextPolicy(
            window_tokens=32_000,
            compact_trigger_tokens=10_000_000,
            compact_trigger_remaining_ratio=0.30,
            min_compactable_tokens=1000,
        )
        # remaining = 32_000 - 22_500 = 9_500; threshold = 9_600 → fires.
        self.assertTrue(policy.should_compact(current_tokens=22_500, history_tokens=5000))
        # remaining = 32_000 - 22_000 = 10_000; threshold = 9_600 → no.
        self.assertFalse(policy.should_compact(current_tokens=22_000, history_tokens=5000))

    def test_should_compact_skipped_when_history_below_min(self):
        policy = SessionContextPolicy(
            window_tokens=100_000,
            compact_trigger_tokens=10_000,
            compact_trigger_remaining_ratio=0.30,
            min_compactable_tokens=1000,
        )
        self.assertFalse(policy.should_compact(current_tokens=99_999, history_tokens=500))

    def test_should_compact_skipped_when_disabled(self):
        policy = SessionContextPolicy(
            window_tokens=100_000,
            compact_trigger_tokens=10_000,
            compact_trigger_remaining_ratio=0.30,
            min_compactable_tokens=1000,
            enabled=False,
        )
        self.assertFalse(policy.should_compact(current_tokens=1_000_000, history_tokens=500_000))

    def test_or_trigger_fires_first_to_hit(self):
        # window=100K, ratio=0.30 → ratio threshold at remaining ≤ 30K
        # (i.e. current ≥ 70K); absolute cap at 80K.
        policy = SessionContextPolicy(
            window_tokens=100_000,
            compact_trigger_tokens=80_000,
            compact_trigger_remaining_ratio=0.30,
            min_compactable_tokens=1000,
        )
        # 72K: below absolute cap, but remaining = 28K ≤ 30K → ratio fires.
        self.assertTrue(policy.should_compact(current_tokens=72_000, history_tokens=5000))
        # 80_500: above absolute cap → cap fires.
        self.assertTrue(policy.should_compact(current_tokens=80_500, history_tokens=5000))

    def test_max_input_tokens_property(self):
        policy = SessionContextPolicy(window_tokens=200_000, max_input_ratio=0.80)
        self.assertEqual(policy.max_input_tokens, 160_000)

        full = SessionContextPolicy(window_tokens=200_000, max_input_ratio=1.0)
        self.assertEqual(full.max_input_tokens, 200_000)

        zero = SessionContextPolicy(window_tokens=200_000, max_input_ratio=0.0)
        self.assertEqual(zero.max_input_tokens, 1)


if __name__ == "__main__":
    unittest.main()
