import unittest
from types import SimpleNamespace
from unittest.mock import patch

from test_support import install_test_stubs

install_test_stubs()

from capabilities import SupervisorCapabilities  # noqa: E402
from orchestrator import SupervisorOrchestrator  # noqa: E402
from planner.planner import PlanAgent, SubAgentEndpoint  # noqa: E402
from summary.summary import SummaryAgent  # noqa: E402


class FakeAgent:
    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


class FakeRunner:
    def __init__(self, agent=None, session_service=None, memory_service=None, app_name="", **kwargs):
        self.agent = agent
        self.session_service = session_service
        self.memory_service = memory_service
        self.app_name = app_name


class FakeLongTermMemoryFactory:
    def __init__(self, base_index="memory-base"):
        self.base_index = base_index
        self.memories = {}

    def get(self, account_id=""):
        safe_account_id = account_id or "unknown"
        if safe_account_id not in self.memories:
            self.memories[safe_account_id] = SimpleNamespace(index=f"{self.base_index}__acct_{safe_account_id}")
        return self.memories[safe_account_id]


def _build_capabilities() -> SupervisorCapabilities:
    return SupervisorCapabilities(
        app_name="superagent-test",
        short_term_memory=SimpleNamespace(session_service=SimpleNamespace()),
        long_term_memory=SimpleNamespace(index="memory-base"),
        knowledgebase=None,
        builtin_tools=[],
        skills=[],
        skills_mode=None,
        auto_save_session=True,
        enable_dynamic_load_skills=False,
        enable_skills_checklist=False,
        long_term_memory_factory=FakeLongTermMemoryFactory(),
    )


def _build_sub_agents() -> list[SubAgentEndpoint]:
    return [
        SubAgentEndpoint(
            agent_name="demo_agent",
            description="demo",
            base_url="http://example.test/a2a/jsonrpc",
            agent_card_id="demo-agent-card",
        )
    ]


class TenantMemoryIsolationTest(unittest.TestCase):
    def test_plan_agent_uses_independent_long_term_memory_per_account_id(self):
        capabilities = _build_capabilities()
        with patch("planner.planner.Agent", FakeAgent), patch("planner.planner.Runner", FakeRunner):
            planner = PlanAgent(_build_sub_agents(), capabilities=capabilities)

            account_a_runner, account_a_validator = planner._get_runners_for_account("account-a")
            account_b_runner, account_b_validator = planner._get_runners_for_account("account-b")
            account_a_runner_again, account_a_validator_again = planner._get_runners_for_account("account-a")

            self.assertEqual("memory-base__acct_account-a", account_a_runner.memory_service.index)
            self.assertEqual("memory-base__acct_account-b", account_b_runner.memory_service.index)
            self.assertIs(account_a_runner, account_a_runner_again)
            self.assertIs(account_a_validator, account_a_validator_again)
            self.assertIsNot(account_a_runner.memory_service, account_b_runner.memory_service)
            self.assertIs(account_a_runner.memory_service, account_a_validator.memory_service)
            self.assertIs(account_b_runner.memory_service, account_b_validator.memory_service)

            planner.close()

    def test_summary_agent_uses_independent_long_term_memory_per_account_id(self):
        capabilities = _build_capabilities()
        with patch("summary.summary.Agent", FakeAgent), patch("summary.summary.Runner", FakeRunner):
            summary = SummaryAgent(capabilities=capabilities)

            account_a_runner = summary._get_runner_for_account("account-a")
            account_b_runner = summary._get_runner_for_account("account-b")
            account_a_runner_again = summary._get_runner_for_account("account-a")

            self.assertEqual("memory-base__acct_account-a", account_a_runner.memory_service.index)
            self.assertEqual("memory-base__acct_account-b", account_b_runner.memory_service.index)
            self.assertIs(account_a_runner, account_a_runner_again)
            self.assertIsNot(account_a_runner.memory_service, account_b_runner.memory_service)

            summary.close()

    def test_orchestrator_completion_verifier_uses_independent_memory_per_account_id(self):
        capabilities = _build_capabilities()
        orchestrator = SupervisorOrchestrator.__new__(SupervisorOrchestrator)
        orchestrator.capabilities = capabilities
        orchestrator.verifier_runner = FakeRunner(memory_service=capabilities.long_term_memory)
        orchestrator._verifier_runner_cache = {}

        with patch("orchestrator.Agent", FakeAgent), patch("orchestrator.Runner", FakeRunner):
            account_a_runner = orchestrator._get_verifier_runner_for_account("account-a")
            account_b_runner = orchestrator._get_verifier_runner_for_account("account-b")
            account_a_runner_again = orchestrator._get_verifier_runner_for_account("account-a")

        self.assertEqual("memory-base__acct_account-a", account_a_runner.memory_service.index)
        self.assertEqual("memory-base__acct_account-b", account_b_runner.memory_service.index)
        self.assertIs(account_a_runner, account_a_runner_again)
        self.assertIsNot(account_a_runner.memory_service, account_b_runner.memory_service)


if __name__ == "__main__":
    unittest.main()
