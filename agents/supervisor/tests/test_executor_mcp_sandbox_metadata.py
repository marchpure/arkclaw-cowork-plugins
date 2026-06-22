from __future__ import annotations

import asyncio
import unittest
from typing import Any

from test_support import install_test_stubs

install_test_stubs()

from capability_registry import (  # noqa: E402
    AdapterRequest,
    CapabilityDescriptor,
    CapabilityRegistry,
    CapabilityType,
    register_mcp_tool_capabilities,
    register_sandbox_skill_capabilities,
)

from executor.executor import Executor  # noqa: E402


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class _RecordingAdapter:
    def __init__(self) -> None:
        self.requests: list[AdapterRequest] = []

    async def execute(self, request: AdapterRequest) -> dict[str, Any]:
        self.requests.append(request)
        return {
            "a2a_task_id": "",
            "state": "completed",
            "result": "ok",
            "artifact_id": "",
            "artifacts": "[]",
        }


class ExecutorMetadataPropagationTests(unittest.TestCase):
    def test_planner_metadata_reaches_adapter(self):
        registry = CapabilityRegistry(
            [
                CapabilityDescriptor(
                    name="jira.create_issue",
                    type=CapabilityType.MCP,
                    description="create jira issue",
                    metadata={"server_id": "jira", "tool_name": "create_issue"},
                    source="mcp",
                ),
            ]
        )
        mcp_adapter = _RecordingAdapter()
        executor = Executor(
            sub_agent_list=[],
            capability_registry=registry,
            adapters={CapabilityType.MCP.value: mcp_adapter},
        )

        class _StubTaskServer:
            def update_task(self, req):
                return {"ok": True}

        executor.task_server_client = _StubTaskServer()

        plan = {
            "task_list": [
                {
                    "sub_task_id": "1",
                    "sub_task_name": "create",
                    "task_prompt": "create issue",
                    "capability_type": CapabilityType.MCP.value,
                    "capability_name": "jira.create_issue",
                    "metadata": {
                        "arguments": {"projectKey": "INFRA", "summary": "fix bug"},
                        "trace_id": "trace-9",
                    },
                }
            ]
        }
        executor.build_graph(
            account_id="acct",
            user_id="u",
            planning_input=plan,
            original_prompt="root",
            root_task_prompt="root",
        )
        _run(executor.execute("task-1"))

        self.assertEqual(1, len(mcp_adapter.requests))
        request = mcp_adapter.requests[0]
        self.assertEqual({"projectKey": "INFRA", "summary": "fix bug"}, request.metadata["arguments"])
        self.assertEqual("trace-9", request.metadata["trace_id"])


class CapabilityRegistrationTests(unittest.TestCase):
    def test_register_mcp_tool_capabilities_writes_to_registry(self):
        from mcp_adapter.models import MCPServerDescriptor, MCPToolDescriptor

        registry = CapabilityRegistry()
        server = MCPServerDescriptor(server_id="jira", account_id="*")
        tool = MCPToolDescriptor(
            server_id="jira",
            name="create_issue",
            qualified_name="jira.create_issue",
            title="Create Issue",
            description="creates a jira issue",
            input_schema={"type": "object"},
            output_schema=None,
            annotations={"destructiveHint": False, "idempotentHint": False},
        )
        register_mcp_tool_capabilities(registry, [(server, tool)])
        cap = registry.get("jira.create_issue")
        self.assertIsNotNone(cap)
        self.assertEqual(CapabilityType.MCP.value, cap.type_value)
        self.assertEqual("jira", cap.metadata["server_id"])

    def test_register_sandbox_skill_capabilities(self):
        registry = CapabilityRegistry()
        register_sandbox_skill_capabilities(
            registry,
            [
                {"skill_id": "bash_runner", "description": "shell", "destructive": True},
            ],
        )
        cap = registry.get("bash_runner")
        self.assertIsNotNone(cap)
        self.assertEqual(CapabilityType.SKILLS_SANDBOX.value, cap.type_value)
        self.assertTrue(cap.metadata["destructive"])


if __name__ == "__main__":
    unittest.main()
