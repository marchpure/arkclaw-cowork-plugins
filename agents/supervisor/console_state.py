"""Shared in-process state for the test console.

The router in `console_routes.py` reaches into this singleton. The
standalone server in `test_console_server.py` builds the default state at
import time; the main `driver/driver.py` can override it via `init_state()`
when it mounts the router under `/console`, so adapters wired into the
driver are reused instead of duplicated.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from capability_registry import (
    CapabilityDescriptor,
    CapabilityRegistry,
    CapabilityType,
    build_builtin_capability_registry,
)
from file_qa import FileQAAdapter, FileQAExecutorAdapter
from files import (
    FileIngestService,
    InMemoryChunkIndex,
    InMemoryFileMetadataStore,
    build_default_registry,
    build_extended_registry,
)
from mcp_adapter import (
    EnvSecretProvider,
    InProcessMCPTransport,
    MCPAdapter,
    MCPAuthProvider,
    MCPDiscoveryService,
    MCPServerDescriptor,
    MCPServerRegistry,
)
from mcp_adapter.executor_bridge import MCPExecutorAdapter
from mcp_adapter.transport import InProcessTool, MCPInvokeResponse
from multimodal import (
    MultimodalAdapter,
    MultimodalDescription,
    MultimodalExecutorAdapter,
    StubDescriber,
    vision_describer_from_env,
)
from progress_bus import ProgressBus, get_global_bus
from sandbox import (
    InMemorySandboxClient,
    SandboxAdapter,
    SandboxArtifact,
    SandboxExecutorAdapter,
    SandboxPolicy,
)

logger = logging.getLogger("arkclaw.console_state")


@dataclass
class ConsoleState:
    metadata_store: Any
    chunk_index: Any
    ingest: Any
    file_qa: Any
    multimodal: Any
    mcp: Any
    sandbox: Any
    capability_registry: CapabilityRegistry
    progress_bus: ProgressBus
    idriver_root: Path


_STATE: ConsoleState | None = None


def init_state(state: ConsoleState) -> None:
    global _STATE
    _STATE = state


def get_state() -> ConsoleState:
    global _STATE
    if _STATE is None:
        _STATE = build_default_state()
    return _STATE


def build_default_state() -> ConsoleState:
    idriver_root = Path(os.getenv("SUPERVISOR_FILES_IDRIVER_ROOT", "/tmp/idriver/console")).resolve()
    idriver_root.mkdir(parents=True, exist_ok=True)

    metadata_store = InMemoryFileMetadataStore()
    chunk_index = InMemoryChunkIndex()
    if os.getenv("CONSOLE_USE_EXTENDED_PARSERS", "true").lower() != "false":
        parser_registry, _skipped = build_extended_registry()
    else:
        parser_registry = build_default_registry()
    ingest = FileIngestService(
        metadata_store=metadata_store,
        parser_registry=parser_registry,
        chunk_index=chunk_index,
        idriver_root=str(idriver_root),
    )

    file_qa_adapter = FileQAAdapter(metadata_store=metadata_store, chunk_index=chunk_index)
    # Live vision LLM when MODEL_AGENT_API_KEY is configured (Volcano ARK
    # / OpenAI-compatible); otherwise fall back to the canned StubDescriber
    # so offline / CI runs stay green. The describer interface is fixed,
    # so the swap is invisible to MultimodalAdapter.
    describer = vision_describer_from_env()
    if describer is None:
        describer = StubDescriber(
            descriptions=[
                MultimodalDescription(
                    text="（演示）此图疑似展示 Q1 收入趋势。",
                    page=1,
                    is_ocr=False,
                ),
                MultimodalDescription(
                    text="OCR demo: Q1 revenue up 18%",
                    page=1,
                    is_ocr=True,
                ),
            ]
        )
        logger.info("multimodal: using StubDescriber (set MODEL_AGENT_API_KEY for live vision)")
    else:
        logger.info(
            "multimodal: vision describer enabled base_url=%s model=%s",
            describer.base_url,
            describer.model,
        )
    multimodal_adapter = MultimodalAdapter(
        metadata_store=metadata_store,
        chunk_index=chunk_index,
        describer=describer,
    )

    mcp_transport = InProcessMCPTransport()
    _register_demo_mcp_tools(mcp_transport)
    mcp_server_registry = MCPServerRegistry(
        [
            MCPServerDescriptor(
                server_id="demo",
                account_id="*",
                transport="in_process",
            )
        ]
    )
    mcp_adapter = MCPAdapter(
        registry=mcp_server_registry,
        discovery=MCPDiscoveryService(transports={"in_process": mcp_transport}),
        auth=MCPAuthProvider(EnvSecretProvider()),
        transports={"in_process": mcp_transport},
    )

    sandbox_client = InMemorySandboxClient()
    _register_demo_sandbox_skills(sandbox_client, idriver_root)
    sandbox_adapter = SandboxAdapter(
        client=sandbox_client,
        policy=SandboxPolicy.from_dict(
            {
                "defaults": {
                    "allow_skills": ["echo", "report_generator"],
                    "destructive_skills": [],
                }
            }
        ),
        approval_checker=lambda _spec: asyncio.sleep(0, result=True),
        poll_min_seconds=0.05,
        poll_max_seconds=0.5,
    )

    capability_registry = build_builtin_capability_registry()
    _register_demo_capabilities(capability_registry)

    return ConsoleState(
        metadata_store=metadata_store,
        chunk_index=chunk_index,
        ingest=ingest,
        file_qa=FileQAExecutorAdapter(file_qa_adapter),
        multimodal=MultimodalExecutorAdapter(multimodal_adapter),
        mcp=MCPExecutorAdapter(mcp_adapter),
        sandbox=SandboxExecutorAdapter(sandbox_adapter),
        capability_registry=capability_registry,
        progress_bus=get_global_bus(),
        idriver_root=idriver_root,
    )


def build_state_from_capabilities(
    capabilities: Any,
    capability_registry: CapabilityRegistry,
    progress_bus: ProgressBus | None = None,
) -> ConsoleState:
    """Build a ConsoleState for the driver-mounted /console.

    Mixing rule (decided after the seed-on-driver 500):
      * File pipeline (metadata_store / chunk_index / ingest / file_qa /
        multimodal): REUSE the driver's instances when present, so an upload
        in the console is visible to a real `/run_task` planner step (and
        vice versa).
      * MCP / Sandbox / capability_registry: ALWAYS use the console's demo
        state. The driver's adapters are configured for production servers
        and have no demo tools / skills, so seed+smoke would either 404 or
        bounce off SandboxPermissionDenied. Demos are scoped to the dev tool
        and shouldn't be leaked into prod registries.
    """
    default = build_default_state()
    driver_ingest = getattr(capabilities, "file_ingest_service", None)
    file_idriver = Path(driver_ingest.idriver_root) if driver_ingest is not None else default.idriver_root
    return ConsoleState(
        metadata_store=getattr(capabilities, "file_metadata_store", None) or default.metadata_store,
        chunk_index=getattr(capabilities, "file_chunk_index", None) or default.chunk_index,
        ingest=driver_ingest or default.ingest,
        file_qa=getattr(capabilities, "file_qa_executor_adapter", None) or default.file_qa,
        multimodal=getattr(capabilities, "multimodal_executor_adapter", None) or default.multimodal,
        # Demo-only — never reuse driver's adapters for these in console mode.
        mcp=default.mcp,
        sandbox=default.sandbox,
        capability_registry=default.capability_registry,
        progress_bus=progress_bus or default.progress_bus,
        idriver_root=file_idriver,
    )


# ---------------------------------------------------------------------------
# Demo content: tools + skills + capability descriptors
# ---------------------------------------------------------------------------


def _register_demo_mcp_tools(transport: InProcessMCPTransport) -> None:
    async def _echo(args: dict) -> MCPInvokeResponse:
        text = str(args.get("text", ""))
        return MCPInvokeResponse(content=[{"type": "text", "text": text}])

    async def _now(_args: dict) -> MCPInvokeResponse:
        import time

        return MCPInvokeResponse(content=[{"type": "text", "text": str(int(time.time()))}])

    async def _fail(args: dict) -> MCPInvokeResponse:
        reason = str(args.get("reason") or "intentional failure")
        return MCPInvokeResponse(
            content=[{"type": "text", "text": reason}],
            is_error=True,
            error_code="demo_failed",
            error_message=reason,
        )

    transport.register_tool(
        "demo",
        InProcessTool(
            name="echo",
            title="Echo",
            description="Echo input text.",
            input_schema={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
            output_schema=None,
            annotations={"idempotentHint": True, "destructiveHint": False},
            handler=_echo,
        ),
    )
    transport.register_tool(
        "demo",
        InProcessTool(
            name="now",
            title="Now",
            description="Return current unix timestamp.",
            input_schema={"type": "object", "additionalProperties": False},
            output_schema=None,
            annotations={"idempotentHint": False, "destructiveHint": False},
            handler=_now,
        ),
    )
    transport.register_tool(
        "demo",
        InProcessTool(
            name="fail",
            title="Fail",
            description="Always returns isError=true.",
            input_schema={"type": "object", "properties": {"reason": {"type": "string"}}},
            output_schema=None,
            annotations={"idempotentHint": True, "destructiveHint": False},
            handler=_fail,
        ),
    )


def _register_demo_sandbox_skills(client: InMemorySandboxClient, idriver_root: Path) -> None:
    async def echo_skill(spec):
        text = str((spec.inputs or {}).get("text", ""))
        workdir = Path(spec.idriver_workdir or str(idriver_root / "sandbox"))
        workdir.mkdir(parents=True, exist_ok=True)
        out_path = workdir / "echo.txt"
        out_path.write_text(text, encoding="utf-8")
        return (
            0,
            f"wrote {out_path.name} ({len(text)} bytes)",
            [
                SandboxArtifact(
                    artifact_id=uuid.uuid4().hex,
                    kind="file",
                    name="echo.txt",
                    idriver_path=str(out_path),
                    size_bytes=len(text.encode("utf-8")),
                    mime_type="text/plain",
                )
            ],
        )

    async def report_skill(spec):
        topic = str((spec.inputs or {}).get("topic") or "demo")
        body = f"# Demo report: {topic}\n\nGenerated by the test console.\n"
        workdir = Path(spec.idriver_workdir or str(idriver_root / "sandbox"))
        workdir.mkdir(parents=True, exist_ok=True)
        out_path = workdir / "report.md"
        out_path.write_text(body, encoding="utf-8")
        return (
            0,
            f"generated report for {topic!r}",
            [
                SandboxArtifact(
                    artifact_id=uuid.uuid4().hex,
                    kind="file",
                    name="report.md",
                    idriver_path=str(out_path),
                    size_bytes=len(body.encode("utf-8")),
                    mime_type="text/markdown",
                )
            ],
        )

    client.register("echo", echo_skill)
    client.register("report_generator", report_skill)


def _register_demo_capabilities(registry: CapabilityRegistry) -> None:
    # Ship input_schema so the SPA can build correct `arguments` payloads —
    # `demo.now` takes no args, so the fallback `{text: prompt}` would trip
    # `Additional properties are not allowed` and look like a console bug.
    demo_tools: list[tuple[str, str, dict[str, Any]]] = [
        (
            "demo.echo",
            "echo",
            {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            },
        ),
        (
            "demo.fail",
            "fail",
            {
                "type": "object",
                "properties": {"reason": {"type": "string"}},
                "additionalProperties": False,
            },
        ),
        (
            "demo.now",
            "now",
            {
                "type": "object",
                "additionalProperties": False,
            },
        ),
    ]
    for name, tool_name, input_schema in demo_tools:
        registry.register(
            CapabilityDescriptor(
                name=name,
                type=CapabilityType.MCP,
                description=f"MCP {tool_name} (in-process)",
                metadata={
                    "server_id": "demo",
                    "tool_name": tool_name,
                    "input_schema": input_schema,
                },
                source="mcp",
            )
        )
    registry.register(
        CapabilityDescriptor(
            name="echo",
            type=CapabilityType.SKILLS_SANDBOX,
            description="Sandbox: write text artifact",
            source="skills_sandbox",
        )
    )
    registry.register(
        CapabilityDescriptor(
            name="report_generator",
            type=CapabilityType.SKILLS_SANDBOX,
            description="Sandbox: draft a markdown report",
            source="skills_sandbox",
        )
    )
    registry.register(
        CapabilityDescriptor(
            name="file_qa",
            type=CapabilityType.FILE_QA,
            description="Ask about uploaded files",
            source="builtin",
        )
    )
    registry.register(
        CapabilityDescriptor(
            name="multimodal",
            type=CapabilityType.MULTIMODAL,
            description="Describe / OCR an uploaded image",
            source="builtin",
        )
    )
