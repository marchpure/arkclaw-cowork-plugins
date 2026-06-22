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
)
from progress_bus import ProgressBus  # noqa: E402

from executor.executor import Executor  # noqa: E402


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class _SimpleAdapter:
    async def execute(self, request: AdapterRequest) -> dict[str, Any]:
        return {
            "a2a_task_id": "",
            "state": "completed",
            "result": "ok",
            "artifact_id": "",
            "artifacts": "[]",
        }


class _StubTaskServer:
    def update_task(self, _req):
        return {"ok": True}


class ExecutorProgressEmissionTests(unittest.TestCase):
    def test_executor_emits_task_and_step_events_in_order(self):
        async def scenario():
            bus = ProgressBus()
            sub = await bus.subscribe(account_id="acct", task_id="task-1")

            registry = CapabilityRegistry(
                [
                    CapabilityDescriptor(
                        name="demo.echo",
                        type=CapabilityType.MCP,
                        description="echo",
                        metadata={"server_id": "demo", "tool_name": "echo"},
                        source="mcp",
                    ),
                ]
            )
            executor = Executor(
                sub_agent_list=[],
                capability_registry=registry,
                adapters={CapabilityType.MCP.value: _SimpleAdapter()},
                progress_bus=bus,
            )
            executor.task_server_client = _StubTaskServer()  # avoid real HTTP

            executor.build_graph(
                account_id="acct",
                user_id="alice",
                planning_input={
                    "task_list": [
                        {
                            "sub_task_id": "1",
                            "sub_task_name": "echo it",
                            "task_prompt": "say hi",
                            "capability_type": CapabilityType.MCP.value,
                            "capability_name": "demo.echo",
                            "metadata": {"arguments": {"text": "hi"}},
                        }
                    ]
                },
                original_prompt="hi",
                root_task_prompt="hi",
            )

            asyncio.create_task(executor.execute("task-1"))

            seen_types: list[str] = []
            seen_statuses: list[str] = []
            seen_step_ids: list[str] = []
            while True:
                evt = await sub.get(timeout=2.0)
                if evt.event_type == "stream.ready":
                    continue
                seen_types.append(evt.event_type)
                seen_statuses.append(evt.status)
                seen_step_ids.append(evt.step_id)
                if evt.event_type == "task.completed":
                    break

            await sub.aclose()
            return seen_types, seen_statuses, seen_step_ids

        types, statuses, step_ids = _run(scenario())

        # Expected ordering: task.started → step.transition(running) →
        # step.transition(completed) → task.completed.
        self.assertEqual(
            ["task.started", "step.transition", "step.transition", "task.completed"],
            types,
        )
        self.assertEqual(
            ["running", "running", "completed", "completed"],
            statuses,
        )
        # Task-level events have empty step_id; step events carry "1".
        self.assertEqual(["", "1", "1", ""], step_ids)

    def test_executor_works_without_bus(self):
        async def scenario():
            registry = CapabilityRegistry(
                [
                    CapabilityDescriptor(name="demo.x", type=CapabilityType.MCP),
                ]
            )
            executor = Executor(
                sub_agent_list=[],
                capability_registry=registry,
                adapters={CapabilityType.MCP.value: _SimpleAdapter()},
            )
            executor.task_server_client = _StubTaskServer()
            executor.build_graph(
                account_id="acct",
                user_id="alice",
                planning_input={
                    "task_list": [
                        {
                            "sub_task_id": "1",
                            "sub_task_name": "x",
                            "task_prompt": "p",
                            "capability_type": CapabilityType.MCP.value,
                            "capability_name": "demo.x",
                        }
                    ]
                },
                original_prompt="p",
                root_task_prompt="p",
            )
            await executor.execute("task-1")

        _run(scenario())


if __name__ == "__main__":
    unittest.main()
