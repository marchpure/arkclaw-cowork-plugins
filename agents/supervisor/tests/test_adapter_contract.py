from __future__ import annotations

import asyncio
import unittest

from test_support import install_test_stubs

install_test_stubs()

from adapter_contract import (  # noqa: E402
    AdapterContractError,
    ArtifactRef,
    CitationRef,
    SourceRef,
    build_adapter_result,
    require_adapter_context,
)
from capability_registry import AdapterRequest, CapabilityDescriptor, CapabilityType  # noqa: E402
from file_qa import FileQAAdapter  # noqa: E402
from files import InMemoryChunkIndex, InMemoryFileMetadataStore  # noqa: E402
from mcp_adapter import (  # noqa: E402
    InMemorySecretProvider,
    MCPAdapter,
    MCPAuthProvider,
    MCPDiscoveryService,
    MCPServerRegistry,
)
from mcp_adapter.adapter import AdapterStepRequest  # noqa: E402
from multimodal import MultimodalAdapter, StubDescriber  # noqa: E402
from sandbox import InMemorySandboxClient, SandboxAdapter, SandboxAdapterRequest, SandboxJobSpec  # noqa: E402


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _adapter_request(*, session_id: str = "sess") -> AdapterRequest:
    return AdapterRequest(
        capability=CapabilityDescriptor(name="file_qa", type=CapabilityType.FILE_QA),
        account_id="acct",
        user_id="alice",
        session_id=session_id,
        task_id="task-1",
        step_id="step-1",
        task_prompt="question",
        metadata={"question": "question", "file_ids": ["file-1"]},
    )


class AdapterContextContractTests(unittest.TestCase):
    def test_context_validator_rejects_missing_required_identity(self):
        with self.assertRaises(AdapterContractError):
            require_adapter_context(
                {
                    "account_id": "acct",
                    "user_id": "alice",
                    "session_id": "",
                    "task_id": "task-1",
                    "step_id": "step-1",
                },
                adapter_name="contract-test",
            )

    def test_file_qa_rejects_missing_session_id_before_retrieval(self):
        adapter = FileQAAdapter(
            metadata_store=InMemoryFileMetadataStore(),
            chunk_index=InMemoryChunkIndex(),
        )

        result = _run(adapter.execute(_adapter_request(session_id="")))

        self.assertEqual("failed", result["state"])
        self.assertEqual("AdapterContractError", result["metadata"]["error_class"])
        self.assertEqual("adapter_context_invalid", result["metadata"]["error_code"])

    def test_multimodal_rejects_missing_session_id_before_file_lookup(self):
        adapter = MultimodalAdapter(
            metadata_store=InMemoryFileMetadataStore(),
            chunk_index=InMemoryChunkIndex(),
            describer=StubDescriber(),
        )
        request = AdapterRequest(
            capability=CapabilityDescriptor(name="multimodal", type=CapabilityType.MULTIMODAL),
            account_id="acct",
            user_id="alice",
            session_id="",
            task_id="task-1",
            step_id="step-1",
            metadata={"file_id": "file-1"},
        )

        result = _run(adapter.execute(request))

        self.assertEqual("failed", result["state"])
        self.assertEqual("AdapterContractError", result["metadata"]["error_class"])

    def test_mcp_rejects_missing_session_id_before_discovery(self):
        adapter = MCPAdapter(
            registry=MCPServerRegistry([]),
            discovery=MCPDiscoveryService(transports={}),
            auth=MCPAuthProvider(InMemorySecretProvider()),
            transports={},
        )

        result = _run(
            adapter.execute(
                AdapterStepRequest(
                    account_id="acct",
                    user_id="alice",
                    session_id="",
                    task_id="task-1",
                    step_id="step-1",
                    capability_name="crm.read",
                )
            )
        )

        self.assertEqual("failed", result["state"])
        self.assertEqual("AdapterContractError", result["metadata"]["error_class"])

    def test_sandbox_rejects_missing_session_id_before_policy(self):
        adapter = SandboxAdapter(client=InMemorySandboxClient())
        spec = SandboxJobSpec(
            skill_id="bash_runner",
            inputs={},
            account_id="acct",
            user_id="alice",
            session_id="",
            task_id="task-1",
            step_id="step-1",
            trace_id="trace-1",
            idriver_workdir="/idriver/acct/alice",
        )

        result = _run(adapter.execute(SandboxAdapterRequest(spec=spec)))

        self.assertEqual("failed", result["state"])
        self.assertEqual("AdapterContractError", result["metadata"]["error_class"])


class UnifiedResultContractTests(unittest.TestCase):
    def test_result_envelope_contains_normalized_sources_citations_and_artifacts(self):
        result = build_adapter_result(
            state="completed",
            result="ok",
            artifact_id="artifact-1",
            sources=[SourceRef(source_id="file-1", source_type="file", account_id="acct")],
            citations=[
                CitationRef(
                    source_id="file-1",
                    source_type="file",
                    citation_id="chunk-1",
                    snippet="hello",
                    page=1,
                )
            ],
            artifacts=[
                ArtifactRef(
                    artifact_id="artifact-1",
                    kind="citation_package",
                    name="citations.json",
                )
            ],
        )

        self.assertEqual("completed", result["state"])
        self.assertEqual("file-1", result["metadata"]["sources"][0]["source_id"])
        self.assertEqual("file-1", result["metadata"]["citations"][0]["file_id"])
        self.assertEqual("citation_package", result["metadata"]["artifacts"][0]["kind"])
        self.assertIn("artifact-1", result["artifacts"])


if __name__ == "__main__":
    unittest.main()
