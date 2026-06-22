"""Tests for the hallucination-reduction layer in console_chat.

Covers two surfaces:
  * `_check_grounding` (pure function over (answer, citations)) — exhaustive
    edge cases on abstain phrase, hard-fact patterns, citation refs.
  * `ChatOrchestrator._compose_answer` — the integration: passthrough when
    file_qa returned its own markdown, and the :grounded / :partial /
    :abstain backend tag.

No real LLM is called: `_llm_synthesize` is monkey-patched per-test, the
same pattern `HistoryThreadingTests` in test_console_chat_threads.py uses
for `_llm_chat`.
"""

from __future__ import annotations

import asyncio
import os
import unittest

from test_support import install_test_stubs

install_test_stubs()

os.environ["CONSOLE_THREAD_STORE_BACKEND"] = "memory"

import console_chat  # noqa: E402
import console_state  # noqa: E402
from console_chat import ChatOrchestrator, _check_grounding  # noqa: E402

console_state._STATE = None


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _adapter_result(
    *,
    mode: str,
    hit_count: int,
    citations: list[dict] | None = None,
    raw: str = "# fake adapter markdown",
    state: str = "completed",
) -> dict:
    return {
        "state": state,
        "result": raw,
        "metadata": {
            "mode": mode,
            "hit_count": hit_count,
            "citations": citations
            if citations is not None
            else [{"file_id": "abc", "page": 1, "snippet": "evidence", "score": 0.9}],
        },
    }


def _orchestrator() -> ChatOrchestrator:
    # `ChatOrchestrator` doesn't itself call the LLM in `_compose_answer` —
    # it routes to `_llm_synthesize` / `_llm_chat`, both of which the tests
    # monkey-patch. The ConsoleState dependency is only consulted by other
    # methods (`run` / `_dispatch_adapter`), not by `_compose_answer`.
    state = console_state.get_state()
    return ChatOrchestrator(state)


# ---------- _check_grounding pure tests ---------------------------------


class CheckGroundingPureTests(unittest.TestCase):
    def test_empty_answer_returns_neutral(self):
        out = _check_grounding(answer="", citations=[])
        self.assertFalse(out["abstain"])
        self.assertEqual([], out["ungrounded_spans"])
        self.assertEqual(set(), out["referenced"])
        self.assertEqual(0.0, out["ungrounded_ratio"])

    def test_short_abstain_phrase_is_detected(self):
        out = _check_grounding(answer="基于现有材料无法回答这一点。", citations=[{}])
        self.assertTrue(out["abstain"])

    def test_long_answer_mentioning_abstain_phrase_is_not_abstain(self):
        # 300+ char answer that happens to contain the phrase — likely
        # narrating ABOUT the abstain, not actually abstaining.
        text = (
            "下面解释一个 RAG 系统中常见的失败模式：" "当模型输出 ‘无法回答’ 这一短语时，说明它判断了证据不足。"
        ) * 10
        out = _check_grounding(answer=text, citations=[{}])
        self.assertFalse(out["abstain"])

    def test_hard_fact_with_citation_is_grounded(self):
        out = _check_grounding(
            answer="合同金额是 ¥120 万元 [1]。",
            citations=[{"file_id": "a"}],
        )
        self.assertFalse(out["abstain"])
        self.assertEqual([], out["ungrounded_spans"])
        self.assertEqual({1}, out["referenced"])

    def test_hard_fact_without_citation_is_ungrounded(self):
        out = _check_grounding(
            answer="合同金额是 ¥120 万元。",
            citations=[{"file_id": "a"}],
        )
        self.assertFalse(out["abstain"])
        self.assertEqual(1, len(out["ungrounded_spans"]))
        self.assertEqual(1.0, out["ungrounded_ratio"])

    def test_iso_date_without_citation_is_ungrounded(self):
        out = _check_grounding(
            answer="服务自 2025-04-01 生效。",
            citations=[{"file_id": "a"}],
        )
        self.assertEqual(1, len(out["ungrounded_spans"]))

    def test_percent_without_citation_is_ungrounded(self):
        out = _check_grounding(
            answer="同比增长 18% 是合理预期。",
            citations=[{"file_id": "a"}],
        )
        self.assertEqual(1, len(out["ungrounded_spans"]))

    def test_clause_keyword_without_citation_is_ungrounded(self):
        out = _check_grounding(
            answer="合同的终止条款规定双方可单方面解除。",
            citations=[{"file_id": "a"}],
        )
        self.assertEqual(1, len(out["ungrounded_spans"]))

    def test_out_of_range_citation_is_ungrounded(self):
        out = _check_grounding(
            answer="金额是 [9]。",
            citations=[{"file_id": "a"}, {"file_id": "b"}],
        )
        # [9] is out of range: only 2 citations were provided.
        self.assertIn("[9]", out["ungrounded_spans"])
        self.assertEqual(set(), out["referenced"])

    def test_mixed_grounded_and_ungrounded_sentences(self):
        out = _check_grounding(
            answer="付款条件是 Net 30 [1]。违约金按 5% 计算。",
            citations=[{"file_id": "a"}],
        )
        # First sentence cited (Net 30 + clause kw), second uncited (5%).
        self.assertEqual(1, len(out["ungrounded_spans"]))
        self.assertEqual({1}, out["referenced"])

    def test_no_hard_facts_is_grounded(self):
        # A purely qualitative answer with no numbers / dates / money /
        # clauses. No [N] required.
        out = _check_grounding(
            answer="供应商表现总体良好，建议续约。",
            citations=[{"file_id": "a"}],
        )
        self.assertEqual([], out["ungrounded_spans"])
        self.assertFalse(out["abstain"])


# ---------- ChatOrchestrator._compose_answer integration -----------------


class ComposeAnswerPassthroughTests(unittest.TestCase):
    """The passthrough gate is the most load-bearing hallucination control:
    when file_qa already produced a grouped-markdown answer, we MUST NOT
    let the LLM re-render it.
    """

    def setUp(self) -> None:
        # Ensure llm_key is non-empty so the synth branch would otherwise fire.
        os.environ["CONSOLE_CHAT_LLM_KEY"] = "test-key"

        self._synth_calls: list[dict] = []

        async def _fake_synth(**kwargs):
            self._synth_calls.append(kwargs)
            return "LLM RE-RENDERED ANSWER"

        self._original_synth = console_chat._llm_synthesize
        console_chat._llm_synthesize = _fake_synth  # type: ignore[assignment]

    def tearDown(self) -> None:
        console_chat._llm_synthesize = self._original_synth  # type: ignore[assignment]
        os.environ.pop("CONSOLE_CHAT_LLM_KEY", None)

    def test_explicit_files_with_hits_skips_llm(self):
        orchestrator = _orchestrator()
        adapter_result = _adapter_result(
            mode="explicit_files",
            hit_count=2,
            raw="# real adapter markdown\n\n- payment terms — Net 30",
        )
        answer, backend, _deferred = _run(
            orchestrator._compose_answer(
                prompt="付款条件是什么？",
                intent_type="single_capability",
                adapter_result=adapter_result,
                capability_name="file_qa",
                messages=[{"role": "user", "content": "付款条件是什么？"}],
            )
        )
        self.assertIn("Net 30", answer)
        self.assertEqual("adapter:file_qa", backend)
        # The LLM must not have been invoked.
        self.assertEqual(0, len(self._synth_calls))

    def test_cross_file_with_hits_skips_llm(self):
        orchestrator = _orchestrator()
        adapter_result = _adapter_result(
            mode="cross_file",
            hit_count=3,
            raw="# cross-file markdown",
        )
        _answer, backend, _deferred = _run(
            orchestrator._compose_answer(
                prompt="对比一下",
                intent_type="single_capability",
                adapter_result=adapter_result,
                capability_name="file_qa",
                messages=[{"role": "user", "content": "对比一下"}],
            )
        )
        self.assertEqual("adapter:file_qa", backend)
        self.assertEqual(0, len(self._synth_calls))

    def test_session_recent_with_hits_still_calls_llm(self):
        # session_recent carries the diagnostic + files_elsewhere hint, so
        # LLM rephrasing is still allowed when hits exist.
        orchestrator = _orchestrator()
        adapter_result = _adapter_result(
            mode="session_recent",
            hit_count=1,
            raw="# session_recent raw",
        )
        answer, backend, _deferred = _run(
            orchestrator._compose_answer(
                prompt="最近上传了什么？",
                intent_type="single_capability",
                adapter_result=adapter_result,
                capability_name="file_qa",
                messages=[{"role": "user", "content": "最近上传了什么？"}],
            )
        )
        self.assertEqual("LLM RE-RENDERED ANSWER", answer)
        # No hard facts in the synth output → :grounded
        self.assertTrue(backend.endswith(":grounded"), backend)
        self.assertEqual(1, len(self._synth_calls))

    def test_explicit_files_with_zero_hits_falls_through_to_synth(self):
        orchestrator = _orchestrator()
        adapter_result = _adapter_result(
            mode="explicit_files",
            hit_count=0,
            raw="",
        )
        # No raw + 0 hits: passthrough guard skipped; synth runs only if
        # citations are non-empty. Here citations is empty after we strip:
        adapter_result["metadata"]["citations"] = []
        answer, backend, _deferred = _run(
            orchestrator._compose_answer(
                prompt="?",
                intent_type="single_capability",
                adapter_result=adapter_result,
                capability_name="file_qa",
                messages=[{"role": "user", "content": "?"}],
            )
        )
        # No citations → synth not called → fallback path
        self.assertEqual("(adapter returned empty)", answer)
        self.assertEqual("adapter:file_qa", backend)
        self.assertEqual(0, len(self._synth_calls))


class ComposeAnswerGroundingTagTests(unittest.TestCase):
    """When the synth path IS taken, the backend tag must reflect what the
    LLM produced."""

    def setUp(self) -> None:
        os.environ["CONSOLE_CHAT_LLM_KEY"] = "test-key"
        self._next_synth_response: str = ""

        async def _fake_synth(**_kwargs):
            return self._next_synth_response

        self._original_synth = console_chat._llm_synthesize
        console_chat._llm_synthesize = _fake_synth  # type: ignore[assignment]

    def tearDown(self) -> None:
        console_chat._llm_synthesize = self._original_synth  # type: ignore[assignment]
        os.environ.pop("CONSOLE_CHAT_LLM_KEY", None)

    def _compose(self, synth_response: str) -> tuple[str, str]:
        self._next_synth_response = synth_response
        orchestrator = _orchestrator()
        adapter_result = _adapter_result(
            mode="session_recent",  # forces synth path
            hit_count=1,
            citations=[{"file_id": "a"}, {"file_id": "b"}],
            raw="# raw",
        )
        # _compose_answer returns a 3-tuple now (the third value is a
        # deferred-LLM payload, only set on direct_answer paths). Tests
        # in this class drive the adapter+synth path, so the third
        # element is always None — discard it.
        answer, backend, _deferred = _run(
            orchestrator._compose_answer(
                prompt="?",
                intent_type="single_capability",
                adapter_result=adapter_result,
                capability_name="file_qa",
                messages=[{"role": "user", "content": "?"}],
            )
        )
        return answer, backend

    def test_abstain_phrase_marks_backend(self):
        answer, backend = self._compose("基于现有材料无法回答这一点。")
        self.assertTrue(backend.endswith(":abstain"), backend)
        # Abstain falls back to raw adapter markdown.
        self.assertIn("# raw", answer)

    def test_hard_fact_without_citation_marks_partial(self):
        _answer, backend = self._compose("合同金额是 ¥120 万元。")
        self.assertTrue(backend.endswith(":partial"), backend)

    def test_well_cited_hard_fact_marks_grounded(self):
        _answer, backend = self._compose("合同金额是 ¥120 万元 [1]。")
        self.assertTrue(backend.endswith(":grounded"), backend)

    def test_out_of_range_citation_marks_partial(self):
        # Only 2 citations available; [9] is out of range.
        _answer, backend = self._compose("金额是 [9]。")
        self.assertTrue(backend.endswith(":partial"), backend)

    def test_qualitative_answer_marks_grounded(self):
        _answer, backend = self._compose("供应商表现良好，建议续约。")
        self.assertTrue(backend.endswith(":grounded"), backend)

    def test_empty_synth_response_falls_through_to_raw(self):
        # An empty synth output is the existing "synth failed" branch —
        # we hand back the raw adapter markdown with the non-tagged backend.
        answer, backend = self._compose("")
        self.assertIn("# raw", answer)
        self.assertEqual("adapter:file_qa", backend)


class BuildMetadataAutoBindTests(unittest.TestCase):
    """`_build_metadata` should auto-bind from the current session FIRST
    and fall back to user-wide (account-scoped) files when the current
    session has none. The user-wide path stamps `auto_bind_notice` so
    the adapter can surface a transparency hint in the answer.
    """

    def setUp(self) -> None:
        # Stash the live console_state store so we can restore it in
        # tearDown — `_orchestrator_with_files` swaps it for an isolated
        # in-memory one, and leaking that swap into sibling tests
        # (especially the HTTP-level test_console_routes_api ones) makes
        # uploads silently disappear into the test-only store.
        self._original_store = _orchestrator().state.metadata_store

    def tearDown(self) -> None:
        _orchestrator().state.metadata_store = self._original_store

    def _orchestrator_with_files(self, *files):
        """Build a ChatOrchestrator backed by an in-memory metadata
        store seeded with the given files."""
        from files import (  # noqa: E402
            FileACL,
            FileLifecycleState,
            FileRecord,
            FileShareScope,
            InMemoryFileMetadataStore,
            build_file_id,
            build_idriver_path,
        )
        from files.models import FileLifecycle

        store = InMemoryFileMetadataStore()
        for spec in files:
            fid = build_file_id()
            acl = FileACL(
                owner_user_id=spec.get("user_id", "alice"),
                account_id=spec.get("account_id", "acct"),
                share_scope=FileShareScope.PRIVATE,
            )
            rec = FileRecord(
                file_id=fid,
                name=spec["name"],
                mime_type=spec.get("mime_type", "text/plain"),
                size_bytes=10,
                sha256="0",
                idriver_path=build_idriver_path(
                    root="/idriver",
                    account_id=acl.account_id,
                    user_id=acl.owner_user_id,
                    file_id=fid,
                    name=spec["name"],
                ),
                acl=acl,
                session_id=spec.get("session_id", "sess-1"),
            )
            object.__setattr__(
                rec,
                "lifecycle",
                FileLifecycle(state=FileLifecycleState.INDEXED),
            )
            store.put(rec)

        orch = _orchestrator()
        # Swap in our store so we control exactly which files exist.
        orch.state.metadata_store = store
        return orch

    def test_file_qa_matches_named_file_over_most_recent(self):
        """When the prompt mentions a filename, auto-bind picks that
        file even if a different one is more recent. The most-recent
        heuristic alone breaks for files like `github-recovery-codes.txt`
        where the user's CN question has zero token overlap with the
        hex-only file content."""
        orch = self._orchestrator_with_files(
            # Most recent: hex-only file, content won't match CN query.
            {"name": "github-recovery-codes.txt", "session_id": "sess-current"},
            # Older file the user actually wants:
            {"name": "supplier_contract.pdf", "session_id": "sess-current"},
        )
        md = orch._build_metadata(
            capability_type="file_qa",
            capability_name="file_qa",
            prompt="关于 supplier_contract.pdf 里面写了什么？",
            account_id="acct",
            user_id="alice",
            session_id="sess-current",
        )
        self.assertEqual("explicit_files", md["mode"])
        # Should match the named PDF, not the most-recent TXT.
        store = orch.state.metadata_store
        bound_record = store.get(
            file_id=md["file_ids"][0],
            account_id="acct",
            user_id="alice",
        )
        self.assertEqual("supplier_contract.pdf", bound_record.name)

    def test_file_qa_named_match_crosses_sessions_with_notice(self):
        orch = self._orchestrator_with_files(
            {"name": "supplier_contract.pdf", "session_id": "sess-other"},
            {"name": "release_notes.md", "session_id": "sess-other"},
        )
        md = orch._build_metadata(
            capability_type="file_qa",
            capability_name="file_qa",
            prompt="关于 supplier_contract 里面提到的网络费用是什么？",
            account_id="acct",
            user_id="alice",
            session_id="brand-new-session",
        )
        self.assertEqual("explicit_files", md["mode"])
        store = orch.state.metadata_store
        bound = store.get(file_id=md["file_ids"][0], account_id="acct", user_id="alice")
        self.assertEqual("supplier_contract.pdf", bound.name)
        # Cross-session match should surface a notice.
        notice = md.get("auto_bind_notice") or ""
        self.assertIn("supplier_contract.pdf", notice)
        self.assertIn("其他对话", notice)

    def test_file_qa_uses_current_session_when_files_present(self):
        orch = self._orchestrator_with_files(
            {"name": "current.txt", "session_id": "sess-current"},
            {"name": "other.txt", "session_id": "sess-other"},
        )
        md = orch._build_metadata(
            capability_type="file_qa",
            capability_name="file_qa",
            prompt="anything",
            account_id="acct",
            user_id="alice",
            session_id="sess-current",
        )
        self.assertEqual("explicit_files", md["mode"])
        # No notice — current session had files.
        self.assertNotIn("auto_bind_notice", md)
        self.assertEqual(1, len(md["file_ids"]))

    def test_file_qa_user_wide_fallback_when_session_empty(self):
        orch = self._orchestrator_with_files(
            {"name": "supplier.pdf", "session_id": "sess-other-1"},
            {"name": "notes.txt", "session_id": "sess-other-2"},
        )
        md = orch._build_metadata(
            capability_type="file_qa",
            capability_name="file_qa",
            prompt="anything",
            account_id="acct",
            user_id="alice",
            session_id="brand-new-session",
        )
        self.assertEqual("explicit_files", md["mode"])
        # Top-1 only: binding both files would mix citations from
        # unrelated documents into a single answer.
        self.assertEqual(1, len(md["file_ids"]))
        # The transparency hint names the picked file.
        notice = md.get("auto_bind_notice") or ""
        self.assertIn("自动引用", notice)
        # Whichever name appears must be a real file we seeded — the
        # store sorts by created_at desc, but the test isn't pinning
        # creation times, so accept either.
        self.assertTrue(
            "supplier.pdf" in notice or "notes.txt" in notice,
            f"notice missing both file names: {notice}",
        )

    def test_file_qa_session_recent_when_user_has_no_files(self):
        orch = self._orchestrator_with_files()  # empty store
        md = orch._build_metadata(
            capability_type="file_qa",
            capability_name="file_qa",
            prompt="anything",
            account_id="acct",
            user_id="alice",
            session_id="any",
        )
        # Neither current nor user-wide had anything: fall through to
        # session_recent so the adapter renders the empty-state hint.
        self.assertEqual("session_recent", md["mode"])
        self.assertNotIn("auto_bind_notice", md)

    def test_multimodal_uses_current_session_image_when_present(self):
        orch = self._orchestrator_with_files(
            {"name": "current.png", "mime_type": "image/png", "session_id": "sess-current"},
            {"name": "other.jpg", "mime_type": "image/jpeg", "session_id": "sess-other"},
        )
        md = orch._build_metadata(
            capability_type="multimodal",
            capability_name="multimodal",
            prompt="what's in this image?",
            account_id="acct",
            user_id="alice",
            session_id="sess-current",
        )
        self.assertIn("file_id", md)
        self.assertNotIn("auto_bind_notice", md)

    def test_multimodal_user_wide_fallback(self):
        orch = self._orchestrator_with_files(
            {"name": "elsewhere.png", "mime_type": "image/png", "session_id": "sess-other"},
        )
        md = orch._build_metadata(
            capability_type="multimodal",
            capability_name="multimodal",
            prompt="describe the image",
            account_id="acct",
            user_id="alice",
            session_id="brand-new-session",
        )
        self.assertIn("file_id", md)
        notice = md.get("auto_bind_notice") or ""
        self.assertIn("elsewhere.png", notice)

    def test_multimodal_no_images_anywhere_returns_scope_fallback_none(self):
        orch = self._orchestrator_with_files(
            # Only a non-image file present.
            {"name": "doc.txt", "mime_type": "text/plain", "session_id": "sess-other"},
        )
        md = orch._build_metadata(
            capability_type="multimodal",
            capability_name="multimodal",
            prompt="describe",
            account_id="acct",
            user_id="alice",
            session_id="any",
        )
        self.assertNotIn("file_id", md)
        self.assertEqual("none", md.get("scope_fallback"))


class AutoBindNoticePropagationTests(unittest.TestCase):
    """When metadata.auto_bind_notice is set on the file_qa request, the
    adapter must prepend it to the result text so the user sees which
    files were auto-bound rather than getting citations from "somewhere"."""

    def test_file_qa_prepends_auto_bind_notice_to_result(self):
        from capability_registry import (  # noqa: E402
            AdapterRequest,
            CapabilityDescriptor,
            CapabilityType,
        )
        from file_qa import FileQAAdapter  # noqa: E402
        from files import (  # noqa: E402
            FileACL,
            FileLifecycleState,
            FileRecord,
            FileShareScope,
            InMemoryChunkIndex,
            InMemoryFileMetadataStore,
            build_file_id,
            build_idriver_path,
        )
        from files.chunker import FileChunk  # noqa: E402
        from files.models import FileLifecycle  # noqa: E402

        store = InMemoryFileMetadataStore()
        fid = build_file_id()
        acl = FileACL(owner_user_id="alice", account_id="acct", share_scope=FileShareScope.PRIVATE)
        rec = FileRecord(
            file_id=fid,
            name="supplier.pdf",
            mime_type="application/pdf",
            size_bytes=10,
            sha256="0",
            idriver_path=build_idriver_path(
                root="/idriver",
                account_id="acct",
                user_id="alice",
                file_id=fid,
                name="supplier.pdf",
            ),
            acl=acl,
            session_id="prior-session",
        )
        object.__setattr__(rec, "lifecycle", FileLifecycle(state=FileLifecycleState.INDEXED))
        store.put(rec)
        index = InMemoryChunkIndex()
        index.upsert(
            account_id="acct",
            user_id="alice",
            chunks=[
                FileChunk(
                    chunk_id="c1",
                    file_id=fid,
                    page=1,
                    text="vendor net 30 payment terms",
                    char_offset=0,
                    char_length=24,
                )
            ],
            session_id="prior-session",
        )

        adapter = FileQAAdapter(metadata_store=store, chunk_index=index)
        request = AdapterRequest(
            capability=CapabilityDescriptor(name="file_qa", type=CapabilityType.FILE_QA),
            task_id="t",
            step_id="s",
            account_id="acct",
            user_id="alice",
            session_id="new-session",
            root_goal="",
            task_prompt="",
            context="",
            deps=[],
            metadata={
                "mode": "explicit_files",
                "file_ids": [fid],
                "question": "payment terms",
                "auto_bind_notice": "📎 当前对话未上传文件，已自动引用 1 个文件",
            },
        )

        async def _exec():
            return await adapter.execute(request)

        result = _run(_exec())
        self.assertEqual("completed", result["state"])
        self.assertTrue(result["result"].startswith("📎 当前对话未上传文件"))


class DeferredLLMStreamingTests(unittest.TestCase):
    """Direct-answer (no adapter) + LLM-key path should defer the actual
    chat-completion call to the SSE route so long-form generations stream
    progressively instead of blocking 30 s and returning '（LLM 调用失败）'.
    """

    def setUp(self) -> None:
        os.environ["CONSOLE_CHAT_LLM_KEY"] = "test-key"

    def tearDown(self) -> None:
        os.environ.pop("CONSOLE_CHAT_LLM_KEY", None)

    def test_direct_answer_with_llm_key_defers_llm_call(self):
        """`_compose_answer` returns an empty answer + a deferred_llm
        payload so chat_stream_route can do the real streaming call.
        Crucial regression guard: without this the path used to
        synchronously call `_llm_chat` with a 30 s timeout."""
        orchestrator = _orchestrator()
        answer, backend, deferred = _run(
            orchestrator._compose_answer(
                prompt="写个 5000 字关于 AI agent 的小说",
                intent_type="direct_answer",
                adapter_result=None,
                capability_name="",
                messages=[{"role": "user", "content": "写个 5000 字关于 AI agent 的小说"}],
            )
        )
        # No eagerly-computed answer — the stream route owns generation.
        self.assertEqual("", answer)
        self.assertTrue(backend.startswith("llm:"), backend)
        assert deferred is not None  # narrow for pyright
        self.assertEqual("direct", deferred["kind"])
        # Messages are threaded through so the SSE route reproduces the
        # same call _llm_chat used to do.
        self.assertEqual(1, len(deferred["messages"]))
        self.assertEqual("user", deferred["messages"][0]["role"])
        self.assertIn("小说", deferred["messages"][0]["content"])

    def test_direct_answer_without_llm_key_falls_back_to_echo(self):
        # Wipe the key set in setUp so we hit the no-key branch.
        os.environ.pop("CONSOLE_CHAT_LLM_KEY", None)
        os.environ.pop("MODEL_AGENT_API_KEY", None)
        orchestrator = _orchestrator()
        answer, backend, deferred = _run(
            orchestrator._compose_answer(
                prompt="hi",
                intent_type="direct_answer",
                adapter_result=None,
                capability_name="",
                messages=[{"role": "user", "content": "hi"}],
            )
        )
        # No key → no deferral; we hand back the echo placeholder so
        # the SSE route just chunks it with the cached-replay path.
        self.assertEqual("echo", backend)
        self.assertIsNone(deferred)
        self.assertIn("你说的是", answer)

    def test_adapter_path_never_defers(self):
        """Adapter results are fully-formed at submit time. The deferred
        slot must stay None so chat_stream_route doesn't try to re-call
        the LLM for an already-answered prompt."""
        orchestrator = _orchestrator()
        adapter_result = _adapter_result(
            mode="explicit_files",
            hit_count=2,
            raw="# adapter answer",
        )
        _answer, _backend, deferred = _run(
            orchestrator._compose_answer(
                prompt="x",
                intent_type="single_capability",
                adapter_result=adapter_result,
                capability_name="file_qa",
                messages=[{"role": "user", "content": "x"}],
            )
        )
        self.assertIsNone(deferred)


if __name__ == "__main__":
    unittest.main()
