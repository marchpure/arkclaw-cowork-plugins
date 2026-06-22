import asyncio
import importlib
import unittest
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import patch

from test_support import install_test_stubs

install_test_stubs()

LlmResponse = importlib.import_module("google.adk.models").LlmResponse
types = importlib.import_module("google.genai.types")
intent_module = importlib.import_module("intent.intent")
PLAN_MODE_MARKER = intent_module.PLAN_MODE_MARKER
IntentAgent = intent_module.IntentAgent
_extract_account_id = intent_module._extract_account_id
_schedule_plan_task = intent_module._schedule_plan_task
after_model_callback = intent_module.after_model_callback
query_router_module = importlib.import_module("query_router")
QUERY_INTENT_STATE_KEY = query_router_module.QUERY_INTENT_STATE_KEY
QUERY_ROUTED_PROMPT_STATE_KEY = query_router_module.QUERY_ROUTED_PROMPT_STATE_KEY
QueryIntentRouter = query_router_module.QueryIntentRouter


class FakePlanExecutor:
    def __init__(self):
        self.submissions = []

    def submit(self, fn, *args):
        self.submissions.append((fn, args))
        future = Future()
        future.set_result(None)
        return future


class FakePlanner:
    def exec_plan_task(self, account_id, user_id, session_id, task_id, prompt):
        return None


class FakeTaskHandler:
    def __init__(self):
        self.calls = []

    def __call__(self, account_id, user_id, session_id, task_id, prompt):
        self.calls.append((account_id, user_id, session_id, task_id, prompt))
        return None


class IntentPlanContextTest(unittest.TestCase):
    def test_extract_account_id_accepts_snake_case_state(self):
        callback_context = SimpleNamespace(state={"account_id": "account-1"})

        self.assertEqual("account-1", _extract_account_id(callback_context))

    def test_submit_plan_task_tool_returns_task_id_without_waiting_for_planner(self):
        callback_context = SimpleNamespace(
            user_id="user-1",
            session=SimpleNamespace(id="session-1"),
            user_content=SimpleNamespace(parts=[SimpleNamespace(text="demo prompt")]),
            state={"accountId": "account-1"},
        )
        plan_executor = FakePlanExecutor()
        intent_agent = IntentAgent.__new__(IntentAgent)
        intent_agent.planner = FakePlanner()
        intent_agent.query_intent_router = QueryIntentRouter()
        intent_agent.plan_executor = plan_executor
        intent_agent._pending_futures = set()

        with patch("intent.intent.uuid4", return_value=SimpleNamespace(hex="task-1")):
            result = asyncio.run(intent_agent.submit_plan_task(callback_context))

        self.assertEqual("task-1", result["task_id"])
        self.assertEqual("semantic_search", result["intent"]["type"])
        self.assertEqual("vector_semantic_search", result["intent"]["retrieval_strategy"])
        self.assertIn("web_search", result["intent"]["recommended_tools"])
        self.assertIn(
            "先索引、再上下文、最后详情",
            result["intent"]["memory_retrieval_policy"],
        )
        self.assertEqual("task-1", callback_context.state["intent_plan_task_id"])
        self.assertIn(
            "type: semantic_search",
            callback_context.state[QUERY_ROUTED_PROMPT_STATE_KEY],
        )
        self.assertIn(
            "retrieval_strategy: vector_semantic_search",
            callback_context.state[QUERY_ROUTED_PROMPT_STATE_KEY],
        )
        self.assertIn(
            "[RecommendedTools]",
            callback_context.state[QUERY_ROUTED_PROMPT_STATE_KEY],
        )
        self.assertIn(
            "先索引、再上下文、最后详情",
            callback_context.state[QUERY_ROUTED_PROMPT_STATE_KEY],
        )
        _, args = plan_executor.submissions[0]
        self.assertEqual("account-1", args[0])
        self.assertEqual("user-1", args[1])
        self.assertEqual("session-1", args[2])
        self.assertEqual("task-1", args[3])
        self.assertIn("type: semantic_search", args[4])
        self.assertIn("demo prompt", args[4])

    def test_submit_plan_task_uses_account_id_env_when_state_account_id_empty(
        self,
    ):
        callback_context = SimpleNamespace(
            user_id="user-1",
            session=SimpleNamespace(id="session-1"),
            user_content=SimpleNamespace(parts=[SimpleNamespace(text="demo prompt")]),
            state={"accountId": ""},
        )
        plan_executor = FakePlanExecutor()
        intent_agent = IntentAgent.__new__(IntentAgent)
        intent_agent.planner = FakePlanner()
        intent_agent.plan_executor = plan_executor
        intent_agent._pending_futures = set()

        with patch.dict("os.environ", {"ACCOUNT_ID": "env-account"}, clear=True):
            with patch(
                "intent.intent.uuid4",
                return_value=SimpleNamespace(hex="task-1"),
            ):
                result = asyncio.run(intent_agent.submit_plan_task(callback_context))

        self.assertEqual("task-1", result["task_id"])
        self.assertEqual("semantic_search", result["intent"]["type"])
        self.assertEqual("vector_semantic_search", result["intent"]["retrieval_strategy"])
        _, args = plan_executor.submissions[0]
        self.assertEqual("env-account", args[0])

    def test_after_model_callback_adds_task_id_to_custom_metadata(self):
        callback_context = SimpleNamespace(state={"intent_plan_task_id": "task-1"})
        llm_response = LlmResponse(custom_metadata={"source": "intent"})

        result = after_model_callback(callback_context, llm_response)

        self.assertIs(result, llm_response)
        self.assertEqual(
            {"source": "intent", "task_id": "task-1"},
            llm_response.custom_metadata,
        )
        self.assertEqual(
            {
                "customMetadata": {
                    "source": "intent",
                    "task_id": "task-1",
                }
            },
            llm_response.model_dump(by_alias=True, exclude_none=True),
        )

    def test_after_model_callback_ignores_missing_task_id(self):
        callback_context = SimpleNamespace(state={})
        llm_response = LlmResponse()

        result = after_model_callback(callback_context, llm_response)

        self.assertIsNone(result)
        self.assertIsNone(llm_response.custom_metadata)

    def test_schedule_plan_task_prefers_injected_task_handler(self):
        callback_context = SimpleNamespace(
            user_id="user-1",
            session=SimpleNamespace(id="session-1"),
            user_content=SimpleNamespace(parts=[SimpleNamespace(text="demo prompt")]),
            state={"accountId": "account-1"},
        )
        plan_executor = FakePlanExecutor()
        task_handler = FakeTaskHandler()

        _schedule_plan_task(
            callback_context,
            task_id="task-2",
            planner=None,
            plan_executor=plan_executor,
            pending_futures=set(),
            task_handler=task_handler,
        )

        submitted_fn, _ = plan_executor.submissions[0]
        self.assertIs(task_handler, submitted_fn)

    def test_prepare_query_intent_writes_state_for_exact_lookup(self):
        callback_context = SimpleNamespace(
            user_content=SimpleNamespace(parts=[SimpleNamespace(text='请精确查询函数名 "build_task_anchor" 的定义')]),
            state={},
        )
        intent_agent = IntentAgent.__new__(IntentAgent)
        intent_agent.query_intent_router = QueryIntentRouter()

        intent = IntentAgent._prepare_query_intent(intent_agent, callback_context)

        self.assertEqual("exact_lookup", intent.type)
        self.assertEqual("kv_exact_lookup", intent.retrieval_strategy)
        self.assertEqual(
            "exact_lookup",
            callback_context.state[QUERY_INTENT_STATE_KEY]["type"],
        )
        self.assertIn(
            "run_code",
            callback_context.state[QUERY_INTENT_STATE_KEY]["recommended_tools"],
        )
        self.assertIn(
            "type: exact_lookup",
            callback_context.state[QUERY_ROUTED_PROMPT_STATE_KEY],
        )
        self.assertIn(
            "retrieval_strategy: kv_exact_lookup",
            callback_context.state[QUERY_ROUTED_PROMPT_STATE_KEY],
        )
        self.assertIn(
            "[RecommendedAgents]",
            callback_context.state[QUERY_ROUTED_PROMPT_STATE_KEY],
        )

    def test_after_model_callback_adds_task_id_metadata_for_scheduled_plan(
        self,
    ):
        callback_context = SimpleNamespace(
            agent_name="intent_agent",
            user_id="user-1",
            session=SimpleNamespace(id="session-1"),
            user_content=SimpleNamespace(parts=[SimpleNamespace(text="demo prompt")]),
            state={
                "accountId": "account-1",
                QUERY_INTENT_STATE_KEY: {
                    "type": "semantic_search",
                    "retrieval_strategy": "vector_semantic_search",
                    "verification_required": True,
                    "reason": "default",
                    "signals": ["default_semantic"],
                },
                QUERY_ROUTED_PROMPT_STATE_KEY: (
                    "[QueryRouter]\nintent:\n  type: semantic_search\n"
                    "  retrieval_strategy: vector_semantic_search\n"
                    "  verification_required: true\n\n"
                    "[OriginalUserRequest]\n"
                    "demo prompt"
                ),
            },
        )
        llm_response = LlmResponse(
            content=types.Content(
                role="model",
                parts=[types.Part(text=f"需要规划\n{PLAN_MODE_MARKER}")],
            ),
            custom_metadata={"existing": "value"},
        )
        plan_executor = FakePlanExecutor()

        with patch("intent.intent.uuid4", return_value=SimpleNamespace(hex="task-2")):
            result = after_model_callback(
                callback_context,
                llm_response,
                planner=FakePlanner(),
                plan_executor=plan_executor,
                pending_futures=set(),
            )

        self.assertIs(result, llm_response)
        self.assertEqual("value", llm_response.custom_metadata["existing"])
        self.assertEqual("task-2", llm_response.custom_metadata["task_id"])
        self.assertEqual("semantic_search", llm_response.custom_metadata["intent"]["type"])
        self.assertEqual(
            "vector_semantic_search",
            llm_response.custom_metadata["intent"]["retrieval_strategy"],
        )
        self.assertEqual("task-2", callback_context.state["intent_plan_task_id"])
        _, args = plan_executor.submissions[0]
        self.assertEqual("account-1", args[0])
        self.assertEqual("user-1", args[1])
        self.assertEqual("session-1", args[2])
        self.assertEqual("task-2", args[3])
        self.assertIn("type: semantic_search", args[4])
        self.assertIn("retrieval_strategy: vector_semantic_search", args[4])
        self.assertIn("demo prompt", args[4])

    def test_after_model_callback_ignores_partial_streaming_chunks(self):
        callback_context = SimpleNamespace(state={"intent_plan_task_id": "task-1"})
        llm_response = LlmResponse(partial=True)

        result = after_model_callback(callback_context, llm_response)

        self.assertIsNone(result)
        self.assertIsNone(llm_response.custom_metadata)


if __name__ == "__main__":
    unittest.main()
