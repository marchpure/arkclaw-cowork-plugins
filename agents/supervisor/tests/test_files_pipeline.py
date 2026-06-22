from __future__ import annotations

import asyncio
import os
import tempfile
import unittest

from test_support import install_test_stubs

install_test_stubs()

from files import (  # noqa: E402
    ChunkScope,
    FileIngestService,
    FileLifecycleState,
    InMemoryChunkIndex,
    InMemoryFileMetadataStore,
    ParserRegistry,
    PlainTextParser,
    chunk_document,
)
from files.chunker import ParsedDocument, ParsedImage, ParsedPage, ParsedTable  # noqa: E402


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class ChunkerTests(unittest.TestCase):
    def test_chunker_emits_text_table_and_image_chunks(self):
        doc = ParsedDocument(
            pages=[
                ParsedPage(
                    page=1,
                    text="alpha paragraph one\n\nalpha paragraph two with more words.",
                    tables=(
                        ParsedTable(
                            table_id="t1",
                            rendered_text="| h1 | h2 |\n| --- | --- |\n| 1 | 2 |",
                            cell_range="A1:B2",
                        ),
                    ),
                    images=(
                        ParsedImage(
                            image_id="i1",
                            ocr_text="chart says revenue up",
                            bbox=(0.0, 0.0, 100.0, 50.0),
                        ),
                    ),
                )
            ]
        )
        chunks = chunk_document(file_id="f1", document=doc, target_chars=200)
        kinds = {c.media_kind for c in chunks}
        self.assertEqual({"text", "table", "ocr"}, kinds)
        for chunk in chunks:
            self.assertEqual("f1", chunk.file_id)
            self.assertEqual(1, chunk.page)
            self.assertTrue(chunk.chunk_id.startswith("f1:"))

    def test_chunker_preserves_char_offset_for_citation(self):
        doc = ParsedDocument(
            pages=[
                ParsedPage(page=1, text="lead-in.\n\nthe key fact lives here.\n\ntail."),
            ]
        )
        chunks = chunk_document(file_id="f2", document=doc, target_chars=20)
        # The "key fact" chunk should report an offset > 0 so the chat UI can
        # highlight the exact span in the source text.
        target = next(c for c in chunks if "key fact" in c.text)
        self.assertGreater(target.char_offset, 0)


class IngestServiceTests(unittest.TestCase):
    def _make_service(self):
        store = InMemoryFileMetadataStore()
        index = InMemoryChunkIndex()
        registry = ParserRegistry(parsers=[PlainTextParser()])
        return store, index, FileIngestService(metadata_store=store, parser_registry=registry, chunk_index=index)

    def test_register_upload_creates_record_in_uploaded_state(self):
        _, _, service = self._make_service()
        result = service.register_upload(
            account_id="acct",
            user_id="alice",
            session_id="s",
            name="a.txt",
            mime_type="text/plain",
            data=b"hello world",
        )
        self.assertEqual(FileLifecycleState.UPLOADED, result.record.lifecycle.state)
        self.assertEqual("acct", result.record.acl.account_id)
        self.assertIn("/acct/alice/files/", result.record.idriver_path)

    def test_parse_and_index_promotes_to_indexed(self):
        store, index, service = self._make_service()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.txt")
            with open(path, "wb") as fh:
                fh.write("alpha paragraph one.\n\nalpha paragraph two has key word.\n".encode("utf-8"))
            upload = service.register_upload(
                account_id="acct",
                user_id="alice",
                session_id="s",
                name="a.txt",
                mime_type="text/plain",
                data=b"placeholder",
            )
            # Rewrite the record so it points at the actual file path.
            record = store.get(file_id=upload.record.file_id, account_id="acct", user_id="alice")
            object.__setattr__(record, "idriver_path", path)
            store.put(record)
            done = _run(
                service.parse_and_index(
                    account_id="acct",
                    user_id="alice",
                    file_id=upload.record.file_id,
                )
            )
        self.assertEqual(FileLifecycleState.INDEXED, done.lifecycle.state)

        hits = index.search(
            query="key word",
            scope=ChunkScope(account_id="acct", user_id="alice"),
            top_k=5,
        )
        self.assertGreaterEqual(len(hits), 1)
        self.assertEqual(upload.record.file_id, hits[0].chunk.file_id)

    def test_parse_failure_marks_parse_failed(self):
        store, _, service = self._make_service()
        upload = service.register_upload(
            account_id="acct",
            user_id="alice",
            session_id="s",
            name="binary.bin",
            mime_type="application/x-unknown",  # no parser registered
            data=b"",
        )
        done = _run(
            service.parse_and_index(
                account_id="acct",
                user_id="alice",
                file_id=upload.record.file_id,
            )
        )
        self.assertEqual(FileLifecycleState.PARSE_FAILED, done.lifecycle.state)
        self.assertIn("no parser", done.lifecycle.parse_error)


class IndexFilterTests(unittest.TestCase):
    def test_index_isolates_across_user(self):
        InMemoryFileMetadataStore()
        index = InMemoryChunkIndex()
        # Manually push two chunks from different users in the same account.
        from files.chunker import FileChunk

        index.upsert(
            account_id="acct",
            user_id="alice",
            chunks=[
                FileChunk(
                    chunk_id="c1",
                    file_id="f-a",
                    page=1,
                    text="alice secret recipe",
                    char_offset=0,
                    char_length=20,
                )
            ],
        )
        index.upsert(
            account_id="acct",
            user_id="bob",
            chunks=[
                FileChunk(
                    chunk_id="c2",
                    file_id="f-b",
                    page=1,
                    text="bob secret recipe",
                    char_offset=0,
                    char_length=18,
                )
            ],
        )
        alice_hits = index.search(
            query="secret",
            scope=ChunkScope(account_id="acct", user_id="alice"),
            top_k=10,
        )
        bob_hits = index.search(
            query="secret",
            scope=ChunkScope(account_id="acct", user_id="bob"),
            top_k=10,
        )
        self.assertEqual(["c1"], [h.chunk.chunk_id for h in alice_hits])
        self.assertEqual(["c2"], [h.chunk.chunk_id for h in bob_hits])

    def test_delete_file_removes_chunks(self):
        from files.chunker import FileChunk

        index = InMemoryChunkIndex()
        index.upsert(
            account_id="acct",
            user_id="alice",
            chunks=[
                FileChunk(
                    chunk_id="c1",
                    file_id="f",
                    page=1,
                    text="data",
                    char_offset=0,
                    char_length=4,
                )
            ],
        )
        removed = index.delete_file(account_id="acct", file_id="f")
        self.assertEqual(1, removed)
        self.assertEqual(
            [],
            index.search(
                query="data",
                scope=ChunkScope(account_id="acct", user_id="alice"),
                top_k=5,
            ),
        )


class TokenizerTests(unittest.TestCase):
    def test_cjk_partial_query_overlaps_with_chunk(self):
        from files.chunker import FileChunk

        index = InMemoryChunkIndex()
        index.upsert(
            account_id="acct",
            user_id="alice",
            chunks=[
                FileChunk(
                    chunk_id="cn1",
                    file_id="f-cn",
                    page=1,
                    text="项目筹备会议纪要：风险与下一步行动",
                    char_offset=0,
                    char_length=20,
                )
            ],
        )
        hits = index.search(
            query="筹备会",
            scope=ChunkScope(account_id="acct", user_id="alice"),
            top_k=5,
        )
        self.assertGreaterEqual(len(hits), 1)
        self.assertEqual("cn1", hits[0].chunk.chunk_id)

    def test_english_query_still_matches_after_tokenizer_change(self):
        from files.chunker import FileChunk

        index = InMemoryChunkIndex()
        index.upsert(
            account_id="acct",
            user_id="alice",
            chunks=[
                FileChunk(
                    chunk_id="en1",
                    file_id="f-en",
                    page=1,
                    text="Net 30 payment terms apply.",
                    char_offset=0,
                    char_length=27,
                )
            ],
        )
        hits = index.search(
            query="payment terms",
            scope=ChunkScope(account_id="acct", user_id="alice"),
            top_k=5,
        )
        self.assertGreaterEqual(len(hits), 1)


if __name__ == "__main__":
    unittest.main()
