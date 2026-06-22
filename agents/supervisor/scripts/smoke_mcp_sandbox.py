"""End-to-end smoke against the local mocks.

Prereq: `bash scripts/run_local_mocks.sh` is running.

Run:

    cd agents/supervisor
    python3 scripts/smoke_mcp_sandbox.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

_supervisor_root = Path(__file__).resolve().parents[1]
if str(_supervisor_root) not in sys.path:
    sys.path.insert(0, str(_supervisor_root))

from mcp_adapter import (  # noqa: E402
    EnvSecretProvider,
    HttpMCPTransport,
    MCPAdapter,
    MCPAuthConfig,
    MCPAuthProvider,
    MCPDiscoveryService,
    MCPServerDescriptor,
    MCPServerRegistry,
)
from mcp_adapter.adapter import AdapterStepRequest  # noqa: E402
from sandbox import (  # noqa: E402
    HTTPSandboxClient,
    SandboxAdapter,
    SandboxAdapterRequest,
    SandboxJobSpec,
    SandboxPolicy,
    SandboxResourceLimits,
)

MCP_URL = os.getenv("MCP_URL", "http://127.0.0.1:9000")
SANDBOX_URL = os.getenv("SANDBOX_URL", "http://127.0.0.1:9100")
ACCOUNT = os.getenv("SMOKE_ACCOUNT", "acct-smoke")
USER = os.getenv("SMOKE_USER", "alice")


async def smoke_mcp() -> None:
    print(f"\n[mcp] target={MCP_URL}")
    transport = HttpMCPTransport()
    registry = MCPServerRegistry(
        [
            MCPServerDescriptor(
                server_id="demo",
                account_id="*",
                transport="http",
                endpoint=MCP_URL,
                auth=MCPAuthConfig(
                    mode="bearer",
                    bearer_token_ref="env://MCP_DEMO_TOKEN",
                )
                if os.getenv("MCP_DEMO_TOKEN")
                else MCPAuthConfig(),
                discovery_ttl_seconds=10,
                call_timeout_seconds=5.0,
            )
        ]
    )
    discovery = MCPDiscoveryService(transports={"http": transport})
    auth = MCPAuthProvider(EnvSecretProvider())
    adapter = MCPAdapter(
        registry=registry,
        discovery=discovery,
        auth=auth,
        transports={"http": transport},
    )

    tools = await discovery.list_tools(registry.get("demo"))
    print(f"[mcp] tools={[t.qualified_name for t in tools]}")

    echo = await adapter.execute(
        AdapterStepRequest(
            account_id=ACCOUNT,
            user_id=USER,
            session_id="sess-1",
            task_id="t1",
            step_id="s1",
            capability_name="demo.echo",
            arguments={"text": "hello from supervisor"},
        )
    )
    print(f"[mcp] echo -> {json.dumps(echo, ensure_ascii=False)}")

    fail = await adapter.execute(
        AdapterStepRequest(
            account_id=ACCOUNT,
            user_id=USER,
            session_id="sess-1",
            task_id="t1",
            step_id="s2",
            capability_name="demo.fail",
            arguments={"reason": "smoke"},
        )
    )
    print(f"[mcp] fail -> {json.dumps(fail, ensure_ascii=False)}")


async def smoke_sandbox() -> None:
    print(f"\n[sandbox] target={SANDBOX_URL}")
    client = HTTPSandboxClient(base_url=SANDBOX_URL)
    policy = SandboxPolicy.from_dict(
        {
            "defaults": {
                "allow_skills": ["echo", "bash_runner"],
                "destructive_skills": ["bash_runner"],
            }
        }
    )
    adapter = SandboxAdapter(
        client=client,
        policy=policy,
        approval_checker=lambda spec: asyncio.sleep(0, result=True),
        poll_min_seconds=0.05,
        poll_max_seconds=0.5,
    )

    spec = SandboxJobSpec(
        skill_id="echo",
        inputs={"text": "hello sandbox"},
        account_id=ACCOUNT,
        user_id=USER,
        session_id="sess",
        task_id="t1",
        step_id="s3",
        trace_id="smoke-1",
        idriver_workdir=os.getenv("SANDBOX_IDRIVER_ROOT", "/tmp/idriver") + f"/{ACCOUNT}/{USER}",
        expected_artifacts=("echo.txt",),
        resource_limits=SandboxResourceLimits(timeout_seconds=10.0),
    )
    result = await adapter.execute(SandboxAdapterRequest(spec=spec))
    print(f"[sandbox] echo -> {json.dumps(result, ensure_ascii=False)}")


async def main() -> None:
    await smoke_mcp()
    await smoke_sandbox()


if __name__ == "__main__":
    asyncio.run(main())
