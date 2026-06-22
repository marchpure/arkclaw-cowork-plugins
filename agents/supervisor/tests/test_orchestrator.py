import importlib
import unittest
from types import SimpleNamespace

from test_support import install_test_stubs

install_test_stubs()

ExecutionRoundResult = importlib.import_module("executor.executor").ExecutionRoundResult
orchestrator_module = importlib.import_module("orchestrator")
CompletionReport = orchestrator_module.CompletionReport
OrchestratorSettings = orchestrator_module.OrchestratorSettings
SupervisorOrchestrator = orchestrator_module.SupervisorOrchestrator


class FakeTaskServerClient:
    def __init__(self):
        self.updated = []
        self.payload = {"Prompt": "给出一份最终结论和验证结果"}

    def create_task(self, req):
        return {"TaskId": req.task_id}

    def update_task(self, req):
        self.updated.append(req)
        return {"TaskId": req.task_id}

    def get_task(self, account_id, user_id, task_id):
        return dict(self.payload)


class SupervisorOrchestratorTest(unittest.TestCase):
    def test_run_task_loop_replans_after_failure_and_completes(self):
        orchestrator = SupervisorOrchestrator.__new__(SupervisorOrchestrator)
        orchestrator.settings = OrchestratorSettings(max_rounds=3, max_stagnation_rounds=2)
        orchestrator.task_server_client = FakeTaskServerClient()
        orchestrator.sub_agents = []
        orchestrator.webhook_url = "http://example.test/callback/webhook"
        orchestrator.webhook_url_api_key = "token"
        orchestrator.capabilities = SimpleNamespace(
            short_term_memory=SimpleNamespace(session_service=SimpleNamespace()),
            long_term_memory=None,
            knowledgebase=None,
            app_name="superagent-test",
        )
        orchestrator.planner = SimpleNamespace(
            generate_plan=lambda **kwargs: (
                '{"task_list":[{"sub_task_id":"1","sub_task_name":"检索","sub_agent":"kb_agent",'
                '"task_prompt":"检索资料","deps":[]},{"sub_task_id":"2","sub_task_name":"总结",'
                '"sub_agent":"writer_agent","task_prompt":"输出结论","deps":["1"]}]}'
            )
        )

        round_results = [
            ExecutionRoundResult(
                results={"task-1_r1_1": "来源: doc-1"},
                node_status={
                    "task-1_r1_1": "completed",
                    "task-1_r1_2": "failed",
                },
                failed_steps=["task-1_r1_2"],
                error_message="writer output incomplete",
            ),
            ExecutionRoundResult(
                results={
                    "task-1_r2_1": "来源: doc-1",
                    "task-1_r2_2": "最终结论：已完成，并附带验证结果",
                },
                node_status={
                    "task-1_r2_1": "completed",
                    "task-1_r2_2": "completed",
                },
                failed_steps=[],
                error_message="",
            ),
        ]

        def fake_run_executor_round(**kwargs):
            return round_results.pop(0)

        completion_reports = [
            CompletionReport(
                done=True,
                reasoning="最终结论和验证结果都已齐备",
                missing_requirements=[],
                follow_up_guidance="",
            )
        ]

        orchestrator._run_executor_round = fake_run_executor_round
        orchestrator._verify_completion = lambda **kwargs: completion_reports.pop(0)

        orchestrator.run_task_loop(
            account_id="account-1",
            user_id="user-1",
            session_id="session-1",
            task_id="task-1",
        )

        self.assertGreaterEqual(len(orchestrator.task_server_client.updated), 3)
        final_update = orchestrator.task_server_client.updated[-1]
        self.assertEqual("completed", final_update.status)
        self.assertEqual("superagent_orchestrator", final_update.plan_type)
        self.assertEqual("2", final_update.metadata["round_index"])
        self.assertEqual("3", final_update.metadata["completed_steps"])
        self.assertEqual("0", final_update.metadata["failed_steps"])

    def test_create_task_marks_orchestrator_mode_metadata(self):
        orchestrator = SupervisorOrchestrator.__new__(SupervisorOrchestrator)
        orchestrator.task_server_client = FakeTaskServerClient()

        orchestrator.create_task(
            account_id="account-1",
            user_id="user-1",
            session_id="session-1",
            task_id="task-1",
            prompt="demo prompt",
        )

        self.assertEqual(1, len(orchestrator.task_server_client.updated))
        update_req = orchestrator.task_server_client.updated[0]
        self.assertEqual("superagent_orchestrator", update_req.plan_type)
        self.assertEqual("orchestrator", update_req.metadata["runtime_mode"])


if __name__ == "__main__":
    unittest.main()
