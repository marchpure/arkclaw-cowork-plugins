from __future__ import annotations

import asyncio
import unittest

from test_support import install_test_stubs

install_test_stubs()

from capability_registry import AdapterRequest, CapabilityDescriptor, CapabilityType  # noqa: E402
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
from files.models import FileLifecycle  # noqa: E402
from multimodal import MultimodalAdapter, MultimodalDescription, StubDescriber  # noqa: E402


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _image_record(*, mime_type: str = "image/png") -> FileRecord:
    file_id = build_file_id()
    rec = FileRecord(
        file_id=file_id,
        name="diagram.png",
        mime_type=mime_type,
        size_bytes=128,
        sha256="0",
        idriver_path=build_idriver_path(
            root="/idriver",
            account_id="acct",
            user_id="alice",
            file_id=file_id,
            name="diagram.png",
        ),
        acl=FileACL(owner_user_id="alice", account_id="acct", share_scope=FileShareScope.PRIVATE),
        session_id="sess",
    )
    object.__setattr__(rec, "lifecycle", FileLifecycle(state=FileLifecycleState.INDEXED))
    return rec


def _request(*, file_id: str, question: str = "") -> AdapterRequest:
    return AdapterRequest(
        capability=CapabilityDescriptor(name="multimodal", type=CapabilityType.MULTIMODAL),
        task_id="t1",
        step_id="s1",
        account_id="acct",
        user_id="alice",
        session_id="sess",
        root_goal="",
        task_prompt=question,
        context="",
        deps=[],
        metadata={"file_id": file_id, "question": question},
    )


class MultimodalAdapterTests(unittest.TestCase):
    def test_ocr_results_become_searchable_chunks(self):
        store = InMemoryFileMetadataStore()
        index = InMemoryChunkIndex()
        rec = _image_record()
        store.put(rec)
        describer = StubDescriber(
            descriptions=[
                MultimodalDescription(
                    text="Q1 revenue 12 million dollars",
                    page=1,
                    bbox=(0.0, 0.0, 200.0, 50.0),
                    image_id="i1",
                    is_ocr=True,
                ),
                MultimodalDescription(
                    text="bar chart with three rising columns",
                    page=1,
                    image_id="i1",
                    is_ocr=False,
                ),
            ]
        )
        adapter = MultimodalAdapter(
            metadata_store=store,
            chunk_index=index,
            describer=describer,
        )
        result = _run(adapter.execute(_request(file_id=rec.file_id, question="revenue Q1")))
        self.assertEqual("completed", result["state"])
        self.assertEqual(2, len(result["metadata"]["descriptions"]))
        citations = result["metadata"]["citations"]
        self.assertTrue(any("revenue" in c["snippet"].lower() for c in citations))

    def test_audio_video_mime_is_rejected(self):
        store = InMemoryFileMetadataStore()
        rec = _image_record(mime_type="video/mp4")
        store.put(rec)
        adapter = MultimodalAdapter(
            metadata_store=store,
            chunk_index=InMemoryChunkIndex(),
            describer=StubDescriber(),
        )
        result = _run(adapter.execute(_request(file_id=rec.file_id)))
        self.assertEqual("failed", result["state"])
        self.assertIn("not supported", result["result"])

    def test_missing_file_id_is_rejected(self):
        adapter = MultimodalAdapter(
            metadata_store=InMemoryFileMetadataStore(),
            chunk_index=InMemoryChunkIndex(),
            describer=StubDescriber(),
        )
        request = AdapterRequest(
            capability=CapabilityDescriptor(name="multimodal", type=CapabilityType.MULTIMODAL),
            task_id="t",
            step_id="s",
            account_id="acct",
            user_id="alice",
            session_id="sess",
            root_goal="",
            task_prompt="",
            context="",
            deps=[],
            metadata={},
        )
        result = _run(adapter.execute(request))
        self.assertEqual("failed", result["state"])
        # Plain-language guidance — tells the user what to DO, not which
        # field is missing.
        self.assertIn("上传一张图片", result["result"])
        # No API jargon should leak through.
        self.assertNotIn("metadata.file_id", result["result"])
        self.assertNotIn("scope_fallback", result["result"])

    def test_cross_user_cannot_access_image(self):
        store = InMemoryFileMetadataStore()
        rec = _image_record()
        store.put(rec)
        adapter = MultimodalAdapter(
            metadata_store=store,
            chunk_index=InMemoryChunkIndex(),
            describer=StubDescriber(
                descriptions=[
                    MultimodalDescription(text="visible only to alice", page=1, is_ocr=True),
                ]
            ),
        )
        request = AdapterRequest(
            capability=CapabilityDescriptor(name="multimodal", type=CapabilityType.MULTIMODAL),
            task_id="t",
            step_id="s",
            account_id="acct",
            user_id="bob",
            session_id="sess",
            root_goal="",
            task_prompt="?",
            context="",
            deps=[],
            metadata={"file_id": rec.file_id, "question": "?"},
        )
        result = _run(adapter.execute(request))
        self.assertEqual("failed", result["state"])  # FilePermissionDenied -> failed


if __name__ == "__main__":
    unittest.main()
