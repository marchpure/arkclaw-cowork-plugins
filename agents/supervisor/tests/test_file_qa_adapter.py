from __future__ import annotations

import asyncio
import json
import unittest

from test_support import install_test_stubs

install_test_stubs()

from capability_registry import AdapterRequest, CapabilityDescriptor, CapabilityType  # noqa: E402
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


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _make_record(*, account_id: str, owner: str, name: str, session_id: str = "sess-1") -> FileRecord:
    file_id = build_file_id()
    acl = FileACL(owner_user_id=owner, account_id=account_id, share_scope=FileShareScope.PRIVATE)
    record = FileRecord(
        file_id=file_id,
        name=name,
        mime_type="text/plain",
        size_bytes=10,
        sha256="0",
        idriver_path=build_idriver_path(
            root="/idriver",
            account_id=account_id,
            user_id=owner,
            file_id=file_id,
            name=name,
        ),
        acl=acl,
        session_id=session_id,
    )
    # mark INDEXED so list_for_user returns it as active
    from files.models import FileLifecycle

    object.__setattr__(record, "lifecycle", FileLifecycle(state=FileLifecycleState.INDEXED))
    return record


def _index_chunk(
    index: InMemoryChunkIndex,
    account_id: str,
    user_id: str,
    file_id: str,
    chunk_id: str,
    page: int,
    text: str,
    session_id: str = "sess-1",
) -> None:
    chunk = FileChunk(
        chunk_id=chunk_id,
        file_id=file_id,
        page=page,
        text=text,
        char_offset=0,
        char_length=len(text),
    )
    index.upsert(account_id=account_id, user_id=user_id, chunks=[chunk], session_id=session_id)


def _request(*, capability_name="file_qa", metadata: dict) -> AdapterRequest:
    return AdapterRequest(
        capability=CapabilityDescriptor(name=capability_name, type=CapabilityType.FILE_QA),
        task_id="t1",
        step_id="s1",
        account_id="acct",
        user_id="alice",
        session_id="sess-1",
        root_goal="",
        task_prompt="",
        context="",
        deps=[],
        metadata=metadata,
    )


class ExplicitFilesScopeTests(unittest.TestCase):
    def test_returns_citations_with_full_metadata(self):
        store = InMemoryFileMetadataStore()
        index = InMemoryChunkIndex()
        rec = _make_record(account_id="acct", owner="alice", name="contract.txt")
        store.put(rec)
        _index_chunk(index, "acct", "alice", rec.file_id, "c1", page=3, text="payment terms net 30 days")

        adapter = FileQAAdapter(metadata_store=store, chunk_index=index)
        result = _run(
            adapter.execute(
                _request(
                    metadata={
                        "mode": "explicit_files",
                        "file_ids": [rec.file_id],
                        "question": "payment terms?",
                    }
                )
            )
        )
        self.assertEqual("completed", result["state"])
        citations = result["metadata"]["citations"]
        self.assertEqual(1, len(citations))
        self.assertEqual(rec.file_id, citations[0]["file_id"])
        self.assertEqual(3, citations[0]["page"])
        self.assertIn("payment terms", citations[0]["snippet"])

    def test_explicit_mode_requires_file_ids(self):
        adapter = FileQAAdapter(
            metadata_store=InMemoryFileMetadataStore(),
            chunk_index=InMemoryChunkIndex(),
        )
        result = _run(
            adapter.execute(
                _request(
                    metadata={
                        "mode": "explicit_files",
                        "question": "?",
                    }
                )
            )
        )
        self.assertEqual("failed", result["state"])
        self.assertEqual("FileQAError", result["metadata"]["error_class"])


class SessionRecentScopeTests(unittest.TestCase):
    def test_resolves_recent_files_via_metadata_store(self):
        store = InMemoryFileMetadataStore()
        index = InMemoryChunkIndex()
        recent = _make_record(account_id="acct", owner="alice", name="latest.txt", session_id="sess-1")
        store.put(recent)
        _index_chunk(
            index, "acct", "alice", recent.file_id, "c1", page=1, text="this is the latest upload", session_id="sess-1"
        )

        adapter = FileQAAdapter(metadata_store=store, chunk_index=index)
        result = _run(
            adapter.execute(
                _request(
                    metadata={
                        "mode": "session_recent",
                        "question": "latest upload",
                        "recent_limit": 5,
                    }
                )
            )
        )
        self.assertEqual("completed", result["state"])
        self.assertEqual(1, len(result["metadata"]["citations"]))
        # No fallback fired — current session had the file.
        self.assertEqual("", result["metadata"]["scope_fallback"])

    def test_session_recent_does_not_leak_files_from_other_sessions(self):
        """Strict session isolation — the previous "widen to user-wide"
        fallback was REMOVED after it surfaced cross-thread bleed: user
        opened a new thread, asked about a file they thought was in
        scope, and got citations from completely unrelated files
        uploaded in a different thread.

        New contract: `session_recent` only looks at the current
        thread's session_id. When that session has no files, return 0
        hits with `scope_fallback="none"`. Callers wanting cross-thread
        retrieval must use `mode=explicit_files` with concrete
        `file_ids` instead.
        """
        store = InMemoryFileMetadataStore()
        index = InMemoryChunkIndex()
        older = _make_record(
            account_id="acct",
            owner="alice",
            name="older.txt",
            session_id="previous-thread-session",
        )
        store.put(older)
        _index_chunk(
            index,
            "acct",
            "alice",
            older.file_id,
            "c1",
            page=1,
            text="vendor A offers Net 30 payment terms",
            session_id="previous-thread-session",
        )

        adapter = FileQAAdapter(metadata_store=store, chunk_index=index)
        # Query runs under a different session_id — simulates the user
        # switching to a fresh thread.
        request = AdapterRequest(
            capability=CapabilityDescriptor(name="file_qa", type=CapabilityType.FILE_QA),
            task_id="t1",
            step_id="s1",
            account_id="acct",
            user_id="alice",
            session_id="brand-new-thread-session",
            root_goal="",
            task_prompt="",
            context="",
            deps=[],
            metadata={"mode": "session_recent", "question": "payment terms"},
        )
        result = _run(adapter.execute(request))
        self.assertEqual("completed", result["state"])
        # Strict isolation: no widening, no leak.
        self.assertEqual("none", result["metadata"]["scope_fallback"])
        self.assertEqual(0, len(result["metadata"]["citations"]))

    def test_fallback_marks_none_when_user_has_no_files(self):
        store = InMemoryFileMetadataStore()
        index = InMemoryChunkIndex()
        adapter = FileQAAdapter(metadata_store=store, chunk_index=index)
        result = _run(
            adapter.execute(
                _request(
                    metadata={
                        "mode": "session_recent",
                        "question": "anything",
                    }
                )
            )
        )
        self.assertEqual("completed", result["state"])
        self.assertEqual(0, result["metadata"]["hit_count"])
        self.assertEqual("none", result["metadata"]["scope_fallback"])


class CrossFileScopeTests(unittest.TestCase):
    def test_cross_file_returns_per_file_evidence(self):
        store = InMemoryFileMetadataStore()
        index = InMemoryChunkIndex()
        a = _make_record(account_id="acct", owner="alice", name="vendor_a.txt")
        b = _make_record(account_id="acct", owner="alice", name="vendor_b.txt")
        store.put(a)
        store.put(b)
        _index_chunk(index, "acct", "alice", a.file_id, "a1", page=1, text="vendor A offers 10 percent rebate")
        _index_chunk(
            index, "acct", "alice", b.file_id, "b1", page=1, text="vendor B offers 12 percent rebate but 30 day terms"
        )

        adapter = FileQAAdapter(metadata_store=store, chunk_index=index)
        result = _run(
            adapter.execute(
                _request(
                    metadata={
                        "mode": "cross_file",
                        "file_ids": [a.file_id, b.file_id],
                        "question": "rebate comparison",
                        "per_file_k": 1,
                        "top_k": 5,
                    }
                )
            )
        )
        self.assertEqual("completed", result["state"])
        breakdown = result["metadata"]["per_file_hits"]
        self.assertEqual({a.file_id, b.file_id}, set(breakdown.keys()))

    def test_cross_file_requires_at_least_two_files(self):
        adapter = FileQAAdapter(
            metadata_store=InMemoryFileMetadataStore(),
            chunk_index=InMemoryChunkIndex(),
        )
        result = _run(
            adapter.execute(
                _request(
                    metadata={
                        "mode": "cross_file",
                        "file_ids": ["only-one"],
                        "question": "?",
                    }
                )
            )
        )
        self.assertEqual("failed", result["state"])


class FileNameEnrichmentTests(unittest.TestCase):
    """`_success` looks up the real `record.name` from the metadata store
    when a chunk didn't carry `metadata.file_name` (the chunker doesn't
    always stamp it). Without this enrichment the SPA falls back to a
    file_id hex prefix like `32f6c6c7`, which is unreadable.
    """

    def test_success_enriches_citations_with_filename(self):
        store = InMemoryFileMetadataStore()
        index = InMemoryChunkIndex()
        rec = _make_record(
            account_id="acct",
            owner="alice",
            name="Gemini Enterprise 详尽分析.pdf",
        )
        store.put(rec)
        # Index the chunk WITHOUT propagating file_name — the legacy
        # state we're patching over.
        _index_chunk(
            index,
            "acct",
            "alice",
            rec.file_id,
            "c1",
            page=1,
            text="本次 Next '26 的核心",
        )

        adapter = FileQAAdapter(metadata_store=store, chunk_index=index)
        result = _run(
            adapter.execute(
                _request(
                    metadata={
                        "mode": "explicit_files",
                        "file_ids": [rec.file_id],
                        "question": "什么是 Next '26 核心？",
                    }
                )
            )
        )

        self.assertEqual("completed", result["state"])
        citations = result["metadata"]["citations"]
        self.assertEqual(1, len(citations))
        # The metadata blob now carries the real filename.
        self.assertEqual(
            "Gemini Enterprise 详尽分析.pdf",
            citations[0]["metadata"]["file_name"],
        )
        # And the rendered markdown surfaces it instead of a hex prefix.
        self.assertIn("Gemini Enterprise 详尽分析.pdf", result["result"])
        # The file_id prefix that USED to appear must not.
        self.assertNotIn(rec.file_id[:8], result["result"])

    def test_enrichment_skips_when_metadata_store_get_raises(self):
        """A FileNotFound (or any store exception) during enrichment must
        not break rendering — the renderer falls back to the file_id[:8]
        heuristic, which is exactly the legacy behaviour.
        """
        rec = _make_record(account_id="acct", owner="alice", name="exists.txt")
        # Index a chunk for a file_id that is NOT in the store. The
        # adapter's `_enrich_citations_with_file_name` will call
        # `metadata_store.get()` and that will raise FileNotFound.
        store = InMemoryFileMetadataStore()
        store.put(rec)  # one real file so ACL doesn't trigger first
        index = InMemoryChunkIndex()
        ghost_id = "ghost1234567890abcdef1234567890ab"
        _index_chunk(
            index,
            "acct",
            "alice",
            ghost_id,
            "c1",
            page=1,
            text="orphan chunk",
        )
        # Make sure the index is still queryable for that ghost id;
        # SUSPEND ACL by adding the chunk under alice's ownership above.

        adapter = FileQAAdapter(metadata_store=store, chunk_index=index)
        result = _run(
            adapter.execute(
                _request(
                    metadata={
                        "mode": "explicit_files",
                        "file_ids": [ghost_id],
                        "question": "orphan?",
                    }
                )
            )
        )
        self.assertEqual("completed", result["state"])
        # No exception, no file_name stamped (store didn't know the id).
        citations = result["metadata"]["citations"]
        self.assertEqual(1, len(citations))
        meta = citations[0].get("metadata") or {}
        self.assertFalse(meta.get("file_name"))


class ZeroOverlapHeadFallbackTests(unittest.TestCase):
    """When the question shares no tokens with the file content (e.g.
    a Chinese question against a hex-only recovery-codes file), TF-IDF
    search returns 0 hits. The adapter falls back to the file's first
    chunks so the synthesis layer can at least describe what's in the
    file rather than emitting a useless empty-state diagnostic.
    """

    def test_explicit_files_falls_back_to_head_when_search_empty(self):
        store = InMemoryFileMetadataStore()
        index = InMemoryChunkIndex()
        rec = _make_record(account_id="acct", owner="alice", name="recovery.txt")
        store.put(rec)
        # File content: only hex codes, zero CN tokens.
        _index_chunk(index, "acct", "alice", rec.file_id, "c1", page=1, text="31345-25e4b\n665d5-7b1f9")
        _index_chunk(index, "acct", "alice", rec.file_id, "c2", page=1, text="ddb2c-fb8b8\ne9cba-93e54")

        adapter = FileQAAdapter(metadata_store=store, chunk_index=index)
        result = _run(
            adapter.execute(
                _request(
                    metadata={
                        "mode": "explicit_files",
                        "file_ids": [rec.file_id],
                        "question": "关于这个文档有什么发现？",  # pure CN, no overlap
                    }
                )
            )
        )
        self.assertEqual("completed", result["state"])
        citations = result["metadata"]["citations"]
        # Head fallback returned the file's chunks, not 0.
        self.assertGreater(len(citations), 0)
        # All citations belong to the pinned file (no leak from other files).
        for c in citations:
            self.assertEqual(rec.file_id, c.get("file_id"))
        # Score is 0.0 for head fallback so the SPA can distinguish.
        self.assertEqual(0.0, citations[0].get("score") or 0.0)


class CrossTenantIsolationTests(unittest.TestCase):
    def test_other_user_cannot_hit_alice_chunks(self):
        store = InMemoryFileMetadataStore()
        index = InMemoryChunkIndex()
        rec = _make_record(account_id="acct", owner="alice", name="secret.txt")
        store.put(rec)
        _index_chunk(index, "acct", "alice", rec.file_id, "c1", page=1, text="alice top secret data")

        adapter = FileQAAdapter(metadata_store=store, chunk_index=index)
        bob_request = AdapterRequest(
            capability=CapabilityDescriptor(name="file_qa", type=CapabilityType.FILE_QA),
            task_id="t",
            step_id="s",
            account_id="acct",
            user_id="bob",
            session_id="sess-1",
            root_goal="",
            task_prompt="",
            context="",
            deps=[],
            metadata={"mode": "explicit_files", "file_ids": [rec.file_id], "question": "secret?"},
        )
        result = _run(adapter.execute(bob_request))
        self.assertEqual("completed", result["state"])
        self.assertEqual(0, len(result["metadata"]["citations"]))


class ArtifactsContractTests(unittest.TestCase):
    def test_artifacts_field_is_valid_json_and_citations_are_in_metadata(self):
        store = InMemoryFileMetadataStore()
        index = InMemoryChunkIndex()
        rec = _make_record(account_id="acct", owner="alice", name="contract.txt")
        store.put(rec)
        _index_chunk(index, "acct", "alice", rec.file_id, "c1", page=2, text="answer here")

        adapter = FileQAAdapter(metadata_store=store, chunk_index=index)
        result = _run(
            adapter.execute(
                _request(
                    metadata={
                        "mode": "explicit_files",
                        "file_ids": [rec.file_id],
                        "question": "answer",
                    }
                )
            )
        )
        artifacts = json.loads(result["artifacts"])
        self.assertEqual(1, len(artifacts))
        self.assertEqual("citation_package", artifacts[0]["kind"])
        decoded = result["metadata"]["citations"]
        self.assertEqual(1, len(decoded))
        for required in ("file_id", "page", "chunk_id", "snippet", "score"):
            self.assertIn(required, decoded[0])
        self.assertEqual("file", result["metadata"]["sources"][0]["source_type"])


class RenderCitationsSummaryTests(unittest.TestCase):
    """Cover the markdown rendering exposed via `result["result"]`."""

    def test_empty_citations_emit_diagnostic_markdown(self):
        from file_qa.adapter import _render_citations_summary

        out = _render_citations_summary("anything", [])
        # Plain-language empty-state — no API jargon.
        self.assertIn("没有找到与问题相关的文件内容", out)
        self.assertIn("常见原因", out)
        # Old jargon must be gone.
        self.assertNotIn("scope_fallback", out)
        self.assertNotIn("mode=session_recent", out)
        self.assertNotIn("metadata.file_ids", out)
        self.assertNotIn("no relevant chunks found", out)
        self.assertNotIn("user-wide", out)
        # No log-file paths leaked to user-facing text.
        self.assertNotIn("logs/", out)
        self.assertNotIn("event=file_qa.call", out)

    def test_non_empty_emits_grouped_markdown_with_file_headings(self):
        from file_qa.adapter import _render_citations_summary

        citations = [
            {
                "file_id": "f" * 32,
                "page": 1,
                "snippet": "alpha snippet",
                "score": 0.8,
                "metadata": {"file_name": "supplier_contract.md"},
            },
            {
                "file_id": "f" * 32,
                "page": 3,
                "snippet": "beta snippet",
                "score": 0.5,
                "metadata": {"file_name": "supplier_contract.md"},
            },
            {
                "file_id": "a" * 32,
                "page": None,
                "snippet": "gamma snippet",
                "score": 0.4,
                "metadata": {"file_name": "project_notes.txt"},
            },
        ]
        out = _render_citations_summary("ignored question", citations)

        # Blockquote header with counts.
        self.assertIn("> 在 **2 个文件 / 3 处片段**", out)
        # File headings use 📄 emoji + display name; raw hex must NOT appear.
        self.assertIn("### 📄 supplier_contract.md", out)
        self.assertIn("### 📄 project_notes.txt", out)
        self.assertNotIn("f" * 32, out)
        self.assertNotIn("a" * 32, out)
        # Bullets are numbered with the 1-based citation index so users can
        # cross-reference to the sources drawer's [N] anchors.
        self.assertIn("- **[1]** p1 — alpha snippet", out)
        self.assertIn("- **[2]** p3 — beta snippet", out)
        # No page → no `p` rendering, but [N] still present.
        self.assertIn("- **[3]** gamma snippet", out)
        # The legacy `**p**` (empty page) artefact must not appear.
        self.assertNotIn("**p**", out)
        # Scores must not leak through to the user.
        self.assertNotIn("score=", out)
        self.assertNotIn("0.800", out)

    def test_falls_back_to_short_id_when_file_name_missing(self):
        from file_qa.adapter import _render_citations_summary

        citations = [
            {
                "file_id": "deadbeefcafebabe1234567890abcdef",
                "page": 2,
                "snippet": "no display name here",
                "score": 0.1,
                "metadata": {},
            }
        ]
        out = _render_citations_summary("q", citations)
        self.assertIn("### 📄 deadbeef", out)
        # The full 32-char id must not be dumped.
        self.assertNotIn("deadbeefcafebabe1234567890abcdef", out)

    def test_snippet_trailing_ellipsis_is_normalised(self):
        from file_qa.adapter import _render_citations_summary

        citations = [
            {
                "file_id": "f" * 32,
                "page": 1,
                "snippet": "something cut off here...",
                "score": 0.2,
                "metadata": {"file_name": "doc.md"},
            }
        ]
        out = _render_citations_summary("q", citations)
        self.assertIn("something cut off here…", out)
        self.assertNotIn("here...", out)

    def test_newlines_within_snippet_are_collapsed_to_space(self):
        """PDF-extracted text routinely carries hard breaks mid-word
        (e.g. `企\\n业级`). Preserving them as markdown line breaks
        produced multi-line bullets that wrapped the chat bubble into
        an unreadable wall. Collapse to space so each bullet renders as
        one logical line; the full content is still visible in the
        sources drawer.
        """
        from file_qa.adapter import _render_citations_summary

        citations = [
            {
                "file_id": "f" * 32,
                "page": 1,
                "snippet": "line one\nline two",
                "score": 0.2,
                "metadata": {"file_name": "doc.md"},
            }
        ]
        out = _render_citations_summary("q", citations)
        self.assertIn("line one line two", out)
        # The legacy hard-break preservation must be gone.
        self.assertNotIn("line one  \nline two", out)

    def test_pdf_mid_word_hard_breaks_are_collapsed(self):
        from file_qa.adapter import _render_citations_summary

        citations = [
            {
                "file_id": "f" * 32,
                "page": 1,
                "snippet": "Gemini Enterprise 与企\n业级Agent能力",
                "score": 0.5,
                "metadata": {"file_name": "doc.pdf"},
            }
        ]
        out = _render_citations_summary("q", citations)
        self.assertIn("企 业级Agent能力", out)

    def test_files_elsewhere_hint_is_user_friendly(self):
        from file_qa.adapter import _render_citations_summary

        out = _render_citations_summary(
            "anything",
            [],
            files_elsewhere=[
                {"name": "contract.pdf", "session_id_abbrev": "abc12345", "file_id": "f1"},
                {"name": "notes.txt", "session_id_abbrev": "def67890", "file_id": "f2"},
            ],
        )
        # Plain-language hint.
        self.assertIn("contract.pdf", out)
        self.assertIn("notes.txt", out)
        # No API jargon, no session_id hex.
        self.assertNotIn("metadata.file_ids", out)
        self.assertNotIn("scope_fallback", out)
        self.assertNotIn("Seed", out)
        # The session_id abbrev should NOT leak — they're internal,
        # users don't need to see them in the user-friendly view.
        self.assertNotIn("abc12345", out)
        self.assertNotIn("def67890", out)
        # The message should explain that files are scoped to the current
        # thread so the user understands what to do next.
        self.assertIn("重新上传", out)

    def test_snippet_hard_cap_truncates_at_160(self):
        from file_qa.adapter import _render_citations_summary

        long_text = "字" * 400
        citations = [
            {
                "file_id": "f" * 32,
                "page": 1,
                "snippet": long_text,
                "score": 0.2,
                "metadata": {"file_name": "doc.md"},
            }
        ]
        out = _render_citations_summary("q", citations)
        # 159 chars + the ellipsis. Verify the truncation marker is present
        # and the full 400-char run did not leak through.
        self.assertIn("…", out)
        self.assertNotIn("字" * 200, out)


if __name__ == "__main__":
    unittest.main()
