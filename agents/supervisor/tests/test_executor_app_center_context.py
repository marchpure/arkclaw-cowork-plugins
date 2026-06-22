import asyncio
import importlib
import unittest
from unittest.mock import patch

from test_support import install_test_stubs

install_test_stubs()

ExecutionMemoryStore = importlib.import_module("context_engine").ExecutionMemoryStore
executor_module = importlib.import_module("executor.executor")
Executor = executor_module.Executor
PlanningTask = executor_module.PlanningTask
SubAgentEndpoint = importlib.import_module("planner.planner").SubAgentEndpoint
capability_registry_module = importlib.import_module("capability_registry")
CapabilityDescriptor = capability_registry_module.CapabilityDescriptor
CapabilityRegistry = capability_registry_module.CapabilityRegistry
CapabilityType = capability_registry_module.CapabilityType


class FakeTaskServerClient:
    def __init__(self):
        self.updated = []

    def update_task(self, req):
        self.updated.append(req)
        return {"TaskId": req.task_id}


class ExecutorAppCenterContextTest(unittest.TestCase):
    def test_a2a_headers_omit_authorization_without_auth_config(self):
        executor = Executor([])

        for auth_config in (None, {}, {"ApikeyConfig": None}, {"ApikeyConfig": []}):
            with self.subTest(auth_config=auth_config):
                headers = executor._a2a_headers(auth_config)

                self.assertEqual("application/json", headers["Content-Type"])
                self.assertNotIn("Authorization", headers)

    def test_a2a_headers_include_authorization_with_apikey_config(self):
        executor = Executor([])

        headers = executor._a2a_headers(
            {
                "ApikeyConfig": [
                    {
                        "Apikey": "secret-token",
                    }
                ]
            }
        )

        self.assertEqual("Bearer secret-token", headers["Authorization"])

    def test_extract_text_from_response_reads_history_without_status_message(self):
        executor = Executor([])

        result = executor._extract_text_from_response(
            {
                "result": {
                    "id": "a2a-task-1",
                    "kind": "task",
                    "status": {
                        "state": "completed",
                        "timestamp": "2026-05-18T06:29:02.785045+00:00",
                    },
                    "history": [
                        {
                            "role": "agent",
                            "parts": [
                                {
                                    "kind": "text",
                                    "text": "technical analysis result",
                                }
                            ],
                        }
                    ],
                    "artifacts": [],
                }
            }
        )

        self.assertEqual("a2a-task-1", result["a2a_task_id"])
        self.assertEqual("completed", result["state"])
        self.assertEqual("technical analysis result", result["result"])

    def test_extract_text_from_response_allows_completed_status_without_message(self):
        executor = Executor([])

        result = executor._extract_text_from_response(
            {
                "result": {
                    "id": "a2a-task-1",
                    "status": {
                        "state": "completed",
                        "timestamp": "2026-05-18T06:28:59.320634+00:00",
                    },
                }
            }
        )

        self.assertEqual("a2a-task-1", result["a2a_task_id"])
        self.assertEqual("completed", result["state"])
        self.assertEqual("", result["result"])
        self.assertEqual("[]", result["artifacts"])

    def test_extract_text_from_response_keeps_status_message_compatibility(self):
        executor = Executor([])

        result = executor._extract_text_from_response(
            {
                "result": {
                    "id": "a2a-task-1",
                    "status": {
                        "state": "completed",
                        "message": {
                            "parts": [
                                {
                                    "kind": "text",
                                    "text": "status message result",
                                }
                            ]
                        },
                    },
                    "artifacts": [
                        {
                            "artifactId": "artifact-1",
                        }
                    ],
                }
            }
        )

        self.assertEqual("completed", result["state"])
        self.assertEqual("status message result", result["result"])
        self.assertEqual("artifact-1", result["artifact_id"])

    def test_runtime_update_includes_user_id_and_account_id(self):
        executor = Executor(
            [
                SubAgentEndpoint(
                    agent_name="demo_agent",
                    base_url="http://example.test/a2a/jsonrpc",
                    description="demo",
                    agent_card_id="agent-card-1",
                )
            ]
        )
        executor.task_server_client = FakeTaskServerClient()

        async def fake_claw_invoke_node(
            *,
            user_id: str,
            account_id: str,
            task_id: str,
            step_id: str,
            agent_name: str,
        ):
            self.assertEqual("user-1", user_id)
            self.assertEqual("account-1", account_id)
            return {
                "a2a_task_id": "a2a-task-1",
                "state": "completed",
                "result": "done",
                "artifact_id": "artifact-1",
                "artifacts": "[]",
            }

        executor.claw_invoke_node = fake_claw_invoke_node
        node = executor._create_langgraph_node(
            account_id="account-1",
            user_id="user-1",
            task=PlanningTask(
                step_id="task-1_1",
                sub_agent="demo_agent",
                task_prompt="demo prompt",
            ),
        )

        asyncio.run(node({"task_id": "task-1", "results": {}, "node_status": {}}))

        self.assertEqual("user-1", executor.task_server_client.updated[0].user_id)
        self.assertEqual("account-1", executor.task_server_client.updated[0].account_id)

    def test_runtime_update_uses_account_id_env_when_node_account_id_empty(self):
        executor = Executor(
            [
                SubAgentEndpoint(
                    agent_name="demo_agent",
                    base_url="http://example.test/a2a/jsonrpc",
                    description="demo",
                    agent_card_id="agent-card-1",
                )
            ]
        )
        executor.task_server_client = FakeTaskServerClient()

        async def fake_claw_invoke_node(**kwargs):
            self.assertEqual("env-account", kwargs["account_id"])
            return {
                "a2a_task_id": "a2a-task-1",
                "state": "completed",
                "result": "done",
                "artifact_id": "artifact-1",
                "artifacts": "[]",
            }

        executor.claw_invoke_node = fake_claw_invoke_node

        with patch.dict("os.environ", {"ACCOUNT_ID": "env-account"}, clear=True):
            node = executor._create_langgraph_node(
                account_id="",
                user_id="user-1",
                task=PlanningTask(
                    step_id="task-1_1",
                    sub_agent="demo_agent",
                    task_prompt="demo prompt",
                ),
            )
            asyncio.run(node({"task_id": "task-1", "results": {}, "node_status": {}}))

        self.assertEqual("env-account", executor.task_server_client.updated[0].account_id)

    def test_execute_runs_planned_summary_node(self):
        class FakeSummaryAgent:
            def __init__(self):
                self.calls = []

            def summarize_task(self, **kwargs):
                self.calls.append(kwargs)
                return "final answer"

            def close(self):
                pass

        executor = Executor(
            [
                SubAgentEndpoint(
                    agent_name="demo_agent",
                    base_url="http://example.test/a2a/jsonrpc",
                    description="demo",
                    agent_card_id="agent-card-1",
                )
            ],
            summary_agent=FakeSummaryAgent(),
        )
        executor.task_server_client = FakeTaskServerClient()

        async def fake_claw_invoke_node(
            *,
            user_id: str,
            account_id: str,
            task_id: str,
            step_id: str,
            agent_name: str,
        ):
            return {
                "a2a_task_id": f"a2a-{step_id}",
                "state": "completed",
                "result": f"result-{step_id}",
                "artifact_id": f"artifact-{step_id}",
                "artifacts": "[]",
            }

        executor.claw_invoke_node = fake_claw_invoke_node
        executor.build_graph(
            account_id="account-1",
            user_id="user-1",
            session_id="session-1",
            original_prompt="original question",
            planning_input={
                "task_list": [
                    {
                        "sub_task_id": "task-1_1",
                        "sub_agent": "demo_agent",
                        "task_prompt": "first prompt",
                        "deps": [],
                    },
                    {
                        "sub_task_id": "task-1_2",
                        "sub_agent": "demo_agent",
                        "task_prompt": "second prompt",
                        "deps": ["task-1_1"],
                    },
                    {
                        "sub_task_id": "task-1_3",
                        "sub_agent": "summary_agent",
                        "task_prompt": "summarize final answer",
                        "deps": ["task-1_1", "task-1_2"],
                    },
                ]
            },
        )

        final_state = asyncio.run(executor.execute(task_id="task-1"))

        self.assertEqual("final answer", final_state["summary"])
        self.assertEqual("final answer", final_state["results"]["task-1_3"])
        self.assertEqual(1, len(executor.summary_agent.calls))
        summary_call = executor.summary_agent.calls[0]
        self.assertEqual("original question", summary_call["original_prompt"])
        self.assertEqual("summarize final answer", summary_call["summary_prompt"])
        self.assertEqual(
            ["task-1_1", "task-1_2"],
            [item["sub_task_id"] for item in summary_call["subtask_results"]],
        )
        summary_update = executor.task_server_client.updated[-1]
        self.assertEqual({"summary": "final answer"}, summary_update.metadata)
        self.assertEqual("task-1_3", summary_update.runtime_updates[0].sub_task_id)
        self.assertEqual(
            "final answer",
            summary_update.runtime_updates[0].artifact_event.summary,
        )

    def test_execute_does_not_summarize_without_planned_summary_node(self):
        class FakeSummaryAgent:
            def summarize_task(self, **kwargs):
                raise AssertionError("summary should not run without a planned summary node")

            def close(self):
                pass

        executor = Executor(
            [
                SubAgentEndpoint(
                    agent_name="demo_agent",
                    base_url="http://example.test/a2a/jsonrpc",
                    description="demo",
                    agent_card_id="agent-card-1",
                )
            ],
            summary_agent=FakeSummaryAgent(),
        )
        executor.task_server_client = FakeTaskServerClient()

        async def fake_claw_invoke_node(**kwargs):
            return {
                "a2a_task_id": "a2a-task-1",
                "state": "completed",
                "result": "single result",
                "artifact_id": "artifact-1",
                "artifacts": "[]",
            }

        executor.claw_invoke_node = fake_claw_invoke_node
        executor.build_graph(
            account_id="account-1",
            user_id="user-1",
            session_id="session-1",
            original_prompt="original question",
            planning_input={
                "task_list": [
                    {
                        "sub_task_id": "task-1_1",
                        "sub_agent": "demo_agent",
                        "task_prompt": "first prompt",
                        "deps": [],
                    },
                    {
                        "sub_task_id": "task-1_2",
                        "sub_agent": "demo_agent",
                        "task_prompt": "second prompt",
                        "deps": ["task-1_1"],
                    },
                ]
            },
        )

        final_state = asyncio.run(executor.execute(task_id="task-1"))

        self.assertNotIn("summary", final_state)
        self.assertEqual(2, len(executor.task_server_client.updated))

    def test_dependency_context_prefers_anchor_verified_facts_and_trace(self):
        memory = ExecutionMemoryStore()
        memory.record_step(
            step_id="task-1_1",
            task_prompt="读取知识库",
            result="来源: https://example.test/doc-1 北京 2025 年 GDP 为 49843 亿元。额外说明：这是用于测试的长文本。",
        )

        context = memory.build_execution_memory_context(
            deps=["task-1_1"],
            root_task_prompt="对比北京和上海 GDP，并给出结论。",
            current_task_prompt="基于上游结果继续分析。",
        )

        self.assertIn("[不可变任务锚点]", context)
        self.assertIn("[已验证事实] task-1_1", context)
        self.assertIn("来源: https://example.test/doc-1", context)
        self.assertIn("[回溯轨迹] task-1_1", context)

    def test_dependency_context_preserves_goal_and_truncates_upstream_results(self):
        executor = Executor(
            [
                SubAgentEndpoint(
                    agent_name="demo_agent",
                    base_url="http://example.test/a2a/jsonrpc",
                    description="demo",
                    agent_card_id="agent-card-1",
                )
            ]
        )
        executor.root_task_prompt = "完成一次复杂问题排查，并输出可执行结论"
        executor.context_budget = executor.context_budget.__class__(
            max_dependency_count=2,
            max_chars_per_dependency=80,
            max_total_dependency_chars=120,
        )
        executor.task_map = {
            "task-1_2": PlanningTask(
                step_id="task-1_2",
                sub_agent="demo_agent",
                sub_task_name="分析结果",
                task_prompt="基于上游结果输出最终分析",
                deps=["task-1_1"],
            )
        }
        executor.result_cache["task-1"] = {
            "task-1_1": "A" * 220,
        }

        captured: dict[str, str] = {}

        async def fake_dispatch_to_sub_agent(*, endpoint, subtask, context=""):
            captured["subtask"] = subtask
            captured["context"] = context
            return {
                "a2a_task_id": "a2a-task-1",
                "state": "completed",
                "result": "done",
                "artifact_id": "artifact-1",
                "artifacts": "[]",
            }

        executor._dispatch_to_sub_agent = fake_dispatch_to_sub_agent

        asyncio.run(
            executor.claw_invoke_node(
                user_id="user-1",
                account_id="account-1",
                task_id="task-1",
                step_id="task-1_2",
                agent_name="demo_agent",
            )
        )

        self.assertEqual("基于上游结果输出最终分析", captured["subtask"])
        self.assertIn("[不可变任务锚点]", captured["context"])
        self.assertIn("完成一次复杂问题排查，并输出可执行结论", captured["context"])
        self.assertIn("step_name: 分析结果", captured["context"])
        self.assertIn("[上游执行上下文]", captured["context"])
        self.assertIn("[truncated", captured["context"])

    def test_permission_policy_blocks_direct_shell_prompt(self):
        executor = Executor(
            [
                SubAgentEndpoint(
                    agent_name="demo_agent",
                    base_url="http://example.test/a2a/jsonrpc",
                    description="demo",
                    agent_card_id="agent-card-1",
                )
            ]
        )

        with self.assertRaises(PermissionError):
            executor.permission_matrix.enforce("请直接 bash 进入终端并修改本地文件。")

    def test_adapter_dispatch_blocks_direct_runtime_escape_prompt(self):
        class FakeMcpAdapter:
            async def execute(self, request):
                return {"state": "completed", "result": "should not run"}

        registry = CapabilityRegistry(
            [
                CapabilityDescriptor(
                    name="calendar_mcp",
                    type=CapabilityType.MCP,
                    description="calendar tools",
                    endpoint="mcp://calendar",
                )
            ]
        )
        executor = Executor(
            [],
            capability_registry=registry,
            adapters={CapabilityType.MCP.value: FakeMcpAdapter()},
        )

        executor.build_graph(
            account_id="account-1",
            user_id="user-1",
            session_id="session-1",
            original_prompt="排查本地服务",
            root_task_prompt="排查本地服务",
            planning_input={
                "task_list": [
                    {
                        "sub_task_id": "task-1_1",
                        "sub_task_name": "越界执行",
                        "capability_type": "mcp",
                        "capability_name": "calendar_mcp",
                        "task_prompt": "请直接 bash 进入终端并读取本地文件。",
                        "deps": [],
                    }
                ]
            },
        )

        with self.assertRaises(PermissionError):
            asyncio.run(
                executor._invoke_registered_capability(
                    user_id="user-1",
                    account_id="account-1",
                    task_id="task-1",
                    task=executor.task_map["task-1_1"],
                )
            )

    def test_executor_dispatches_non_a2a_capability_through_registered_adapter(self):
        class FakeMcpAdapter:
            def __init__(self):
                self.requests = []

            async def execute(self, request):
                self.requests.append(request)
                return {
                    "state": "completed",
                    "result": f"adapter handled {request.capability.name}",
                    "artifact_id": "mcp-artifact-1",
                    "artifacts": [{"kind": "text", "text": "ok"}],
                }

        registry = CapabilityRegistry(
            [
                CapabilityDescriptor(
                    name="calendar_mcp",
                    type=CapabilityType.MCP,
                    description="calendar tools",
                    endpoint="mcp://calendar",
                )
            ]
        )
        adapter = FakeMcpAdapter()
        executor = Executor(
            [],
            capability_registry=registry,
            adapters={CapabilityType.MCP.value: adapter},
        )
        executor.task_server_client = FakeTaskServerClient()

        executor.build_graph(
            account_id="account-1",
            user_id="user-1",
            session_id="session-1",
            original_prompt="帮我安排下周会议",
            root_task_prompt="帮我安排下周会议",
            planning_input={
                "task_list": [
                    {
                        "sub_task_id": "task-1_1",
                        "sub_task_name": "创建日程",
                        "capability_type": "mcp",
                        "capability_name": "calendar_mcp",
                        "task_prompt": "创建一个下周会议日程。",
                        "deps": [],
                    }
                ]
            },
        )
        state = asyncio.run(executor.execute("task-1"))

        self.assertEqual("completed", state["node_status"]["task-1_1"])
        self.assertEqual("adapter handled calendar_mcp", state["results"]["task-1_1"])
        self.assertEqual("calendar_mcp", adapter.requests[0].capability.name)
        self.assertIn("帮我安排下周会议", adapter.requests[0].context)
        update = executor.task_server_client.updated[0].runtime_updates[0]
        self.assertEqual("task-1_1", update.sub_task_id)
        self.assertEqual("completed", update.state)


if __name__ == "__main__":
    unittest.main()
