import asyncio
import importlib
import json
import unittest
from unittest.mock import patch

from harness import AssuranceSettings
from test_support import install_test_stubs

install_test_stubs()

planner_module = importlib.import_module("planner.planner")
PlanAgent = planner_module.PlanAgent
PlanningResult = planner_module.PlanningResult
PlanningTask = planner_module.PlanningTask


class FakeRunner:
    def __init__(self):
        self.loops = []
        self.session_ids = []
        self.messages = []

    async def run(self, *, messages: str, session_id: str, user_id: str) -> str:
        self.loops.append(asyncio.get_running_loop())
        self.session_ids.append(session_id)
        self.messages.append(messages)
        await asyncio.sleep(0)
        return json.dumps(
            {
                "task_list": [
                    {
                        "sub_task_id": "1",
                        "sub_task_name": "demo",
                        "sub_agent": "demo_agent",
                        "task_prompt": messages,
                        "deps": [],
                    }
                ]
            }
        )


class FakeStructuredRunner(FakeRunner):
    async def run(self, *, messages: str, session_id: str, user_id: str) -> PlanningResult:
        self.loops.append(asyncio.get_running_loop())
        self.session_ids.append(session_id)
        self.messages.append(messages)
        await asyncio.sleep(0)
        return PlanningResult(
            task_list=[
                PlanningTask(
                    sub_task_id="1",
                    sub_task_name="demo",
                    sub_agent="demo_agent",
                    task_prompt=messages,
                    deps=[],
                )
            ]
        )


class FakeTaskServerClient:
    def __init__(self):
        self.created = []
        self.updated = []

    def create_task(self, req):
        self.created.append(req)
        return {"TaskId": req.task_id}

    def update_task(self, req):
        self.updated.append(req)
        return {"TaskId": req.task_id}


class FakeSessionService:
    def __init__(self):
        self.sessions = {}
        self.created = []
        self.get_calls = []
        self.close_loop = None

    async def get_session(self, *, app_name: str, user_id: str, session_id: str):
        self.get_calls.append(session_id)
        return self.sessions.get((app_name, user_id, session_id))

    async def create_session(self, *, app_name: str, user_id: str, state=None, session_id=None):
        session = {
            "app_name": app_name,
            "user_id": user_id,
            "session_id": session_id,
            "state": state or {},
        }
        self.sessions[(app_name, user_id, session_id)] = session
        self.created.append(session)
        return session

    async def close(self):
        self.close_loop = asyncio.get_running_loop()


class FakeShortTermMemory:
    def __init__(self):
        self.session_service = FakeSessionService()


def build_plan_agent_with_fakes() -> tuple[PlanAgent, FakeRunner, FakeTaskServerClient]:
    planner = PlanAgent.__new__(PlanAgent)
    runner = FakeRunner()
    task_server_client = FakeTaskServerClient()
    short_term_memory = FakeShortTermMemory()
    planner.short_term_memory = short_term_memory
    planner.runner = runner
    planner.task_server_client = task_server_client
    planner.assurance_settings = AssuranceSettings(
        self_consistency_paths=1,
        fact_vote_threshold=0.6,
        reflection_rounds=0,
        dual_validation_enabled=False,
    )
    planner.assurance_metrics_by_task = {}
    return planner, runner, task_server_client


class PlanAgentEventLoopTest(unittest.TestCase):
    def test_prefix_task_ids_accepts_json_fenced_planning_response(self):
        planner = PlanAgent.__new__(PlanAgent)
        plan = """
基于您的请求，我需要创建一个包含两个步骤的计划。

```json
{
  "task_list": [
    {
      "sub_task_id": "1",
      "sub_task_name": "查询天气",
      "sub_agent": "weather_reporter",
      "task_prompt": "查询北京天气",
      "deps": []
    },
    {
      "sub_task_id": "2",
      "sub_task_name": "穿衣建议",
      "sub_agent": "clothing_suggester",
      "task_prompt": "基于依赖步骤的结果继续处理",
      "deps": ["1"]
    }
  ]
}
```
"""

        result = json.loads(planner._prefix_task_ids(plan, "task-1"))

        self.assertEqual("task-1_1", result["task_list"][0]["sub_task_id"])
        self.assertEqual("task-1_2", result["task_list"][1]["sub_task_id"])
        self.assertEqual(["task-1_1"], result["task_list"][1]["deps"])

    def test_prefix_task_ids_extracts_json_object_from_explanatory_text(self):
        planner = PlanAgent.__new__(PlanAgent)
        plan = (
            "规划如下："
            '{"task_list":[{"sub_task_id":"1","sub_task_name":"demo",'
            '"sub_agent":"demo_agent","task_prompt":"use {literal} braces","deps":[]}]}'
            "请执行。"
        )

        result = json.loads(planner._prefix_task_ids(plan, "task-2"))

        self.assertEqual("task-2_1", result["task_list"][0]["sub_task_id"])
        self.assertEqual("use {literal} braces", result["task_list"][0]["task_prompt"])

    def test_prefix_task_ids_rejects_missing_task_list(self):
        planner = PlanAgent.__new__(PlanAgent)

        with self.assertRaisesRegex(ValueError, "task_list"):
            planner._prefix_task_ids('{"not_task_list":[]}', "task-1")

    def test_exec_plan_task_reuses_long_lived_runner_event_loop(self):
        planner, runner, task_server_client = build_plan_agent_with_fakes()

        planner.exec_plan_task("account-1", "user-1", "session-1", "task-1", "first prompt")
        planner.exec_plan_task("account-1", "user-1", "session-1", "task-2", "second prompt")

        self.assertEqual(2, len(runner.loops))
        self.assertIs(runner.loops[0], runner.loops[1])
        self.assertFalse(runner.loops[0].is_closed())
        self.assertEqual(["plan_s_task-1:sc:1", "plan_s_task-2:sc:1"], runner.session_ids)
        self.assertEqual(
            ["plan_s_task-1", "plan_s_task-2"],
            [session["session_id"] for session in planner.short_term_memory.session_service.created],
        )
        self.assertEqual(
            ["plan_s_task-1", "plan_s_task-2"],
            planner.short_term_memory.session_service.get_calls,
        )
        self.assertEqual("account-1", task_server_client.created[0].account_id)
        self.assertEqual("account-1", task_server_client.updated[0].account_id)
        self.assertIn("[不可变任务锚点]", runner.messages[0])
        self.assertIn("task_id: task-1", runner.messages[0])
        self.assertIn("原始用户目标：", runner.messages[0])
        self.assertIn("first prompt", runner.messages[0])
        self.assertIn("task-1", planner.assurance_metrics_by_task)
        self.assertEqual(0, planner.assurance_metrics_by_task["task-1"].validation_attempts)

        planner.close()
        self.assertIs(
            planner.short_term_memory.session_service.close_loop,
            runner.loops[0],
        )
        self.assertTrue(runner.loops[0].is_closed())

    def test_exec_plan_task_syncs_json_plan_from_structured_runner_response(self):
        planner, _, task_server_client = build_plan_agent_with_fakes()
        runner = FakeStructuredRunner()
        planner.runner = runner

        planner.exec_plan_task("account-1", "user-1", "session-1", "task-1", "prompt")

        self.assertEqual(1, len(task_server_client.updated))
        update_req = task_server_client.updated[0]
        self.assertIsNone(update_req.status)
        plan = json.loads(update_req.plan)
        self.assertEqual("task-1_1", plan["task_list"][0]["sub_task_id"])
        self.assertEqual([], plan["task_list"][0]["deps"])

        planner.close()

    def test_exec_plan_task_uses_account_id_env_when_argument_empty(self):
        planner, _, task_server_client = build_plan_agent_with_fakes()

        with patch.dict("os.environ", {"ACCOUNT_ID": "env-account"}, clear=True):
            planner.exec_plan_task("", "user-1", "session-1", "task-1", "prompt")

        self.assertEqual("env-account", task_server_client.created[0].account_id)
        self.assertEqual("env-account", task_server_client.updated[0].account_id)

        planner.close()

    def test_exec_plan_task_reuses_existing_planner_session(self):
        planner, runner, _ = build_plan_agent_with_fakes()
        session_service = planner.short_term_memory.session_service
        session_service.sessions[(planner.APP_NAME, "user-1", "plan_s_task-1")] = {
            "app_name": planner.APP_NAME,
            "user_id": "user-1",
            "session_id": "plan_s_task-1",
            "state": {
                "taskId": "task-1",
                "sourceSessionId": "session-1",
            },
        }

        planner.exec_plan_task("account-1", "user-1", "session-1", "task-1", "prompt")

        self.assertEqual([], session_service.created)
        self.assertEqual(["plan_s_task-1"], session_service.get_calls)
        self.assertEqual(["plan_s_task-1:sc:1"], runner.session_ids)

        planner.close()


if __name__ == "__main__":
    unittest.main()
