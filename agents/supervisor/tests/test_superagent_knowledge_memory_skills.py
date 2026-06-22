import importlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from test_support import install_test_stubs

install_test_stubs()

ShortTermMemory = importlib.import_module("veadk.memory.short_term_memory").ShortTermMemory
capabilities_module = importlib.import_module("capabilities")
SupervisorCapabilities = capabilities_module.SupervisorCapabilities
build_superagent_system_constraints = capabilities_module.build_superagent_system_constraints
IntentAgent = importlib.import_module("intent.intent").IntentAgent
planner_module = importlib.import_module("planner.planner")
PlanAgent = planner_module.PlanAgent
SubAgentEndpoint = planner_module.SubAgentEndpoint
SummaryAgent = importlib.import_module("summary.summary").SummaryAgent


def _build_sub_agents() -> list[SubAgentEndpoint]:
    return [
        SubAgentEndpoint(
            agent_name="demo_agent",
            description="demo description",
            base_url="http://example.test/a2a/jsonrpc",
            agent_card_id="resource-1",
        )
    ]


class FakeAgent:
    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


class FakeRunner:
    def __init__(
        self,
        agent=None,
        session_service=None,
        memory_service=None,
        app_name="",
        **kwargs,
    ):
        self.agent = agent
        self.session_service = session_service
        self.memory_service = memory_service
        self.app_name = app_name


def _build_capabilities() -> SupervisorCapabilities:
    def fake_web_search(*args, **kwargs):
        return []

    def fake_run_code(*args, **kwargs):
        return ""

    def fake_execute_skills(*args, **kwargs):
        return ""

    return SupervisorCapabilities(
        app_name="superagent-test",
        short_term_memory=SimpleNamespace(
            backend="postgresql",
            session_service=SimpleNamespace(),
        ),
        long_term_memory=SimpleNamespace(
            backend="viking",
            index="superagent-test",
        ),
        knowledgebase=SimpleNamespace(
            backend="viking",
            index="superagent-test",
        ),
        builtin_tools=[fake_web_search, fake_run_code, fake_execute_skills],
        skills=["/tmp/superagent-skills"],
        skills_mode="skills_sandbox",
        auto_save_session=True,
        enable_dynamic_load_skills=False,
        enable_skills_checklist=False,
    )


class SuperAgentAbilityWiringTest(unittest.TestCase):
    def test_plan_agent_mounts_memory_knowledge_and_skills(self):
        capabilities = _build_capabilities()
        with (
            patch("planner.planner.Agent", FakeAgent),
            patch("planner.planner.Runner", FakeRunner),
        ):
            planner = PlanAgent(_build_sub_agents(), capabilities=capabilities)

            self.assertIs(planner.short_term_memory, capabilities.short_term_memory)
            self.assertIs(planner.long_term_memory, capabilities.long_term_memory)
            self.assertIs(planner.knowledgebase, capabilities.knowledgebase)
            self.assertEqual(
                ["fake_web_search", "fake_run_code", "fake_execute_skills"],
                [tool.__name__ for tool in planner.agent.tools],
            )
            self.assertEqual(capabilities.skills, planner.agent.skills)
            self.assertEqual(capabilities.skills_mode, planner.agent.skills_mode)
            self.assertIn("Skills Sandbox", planner.agent.instruction)
            self.assertIn("共享 iDriver", planner.agent.instruction)
            self.assertIn("可用 tools：", planner.agent.instruction)
            self.assertIn("先索引、再上下文、最后详情", planner.agent.instruction)
            self.assertIn("summary_agent", planner.agent.instruction)

            planner.close()

    def test_plan_agent_clones_real_short_term_memory_for_background_loop(self):
        capabilities = _build_capabilities()
        shared_memory = ShortTermMemory(backend="local")
        capabilities = SupervisorCapabilities(
            app_name=capabilities.app_name,
            short_term_memory=shared_memory,
            long_term_memory=capabilities.long_term_memory,
            knowledgebase=capabilities.knowledgebase,
            builtin_tools=capabilities.builtin_tools,
            skills=capabilities.skills,
            skills_mode=capabilities.skills_mode,
            auto_save_session=capabilities.auto_save_session,
            enable_dynamic_load_skills=capabilities.enable_dynamic_load_skills,
            enable_skills_checklist=capabilities.enable_skills_checklist,
        )

        with (
            patch("planner.planner.Agent", FakeAgent),
            patch("planner.planner.Runner", FakeRunner),
        ):
            planner = PlanAgent(_build_sub_agents(), capabilities=capabilities)

            self.assertIsNot(planner.short_term_memory, shared_memory)
            self.assertEqual(shared_memory.backend, planner.short_term_memory.backend)
            self.assertIsNot(
                planner.short_term_memory.session_service,
                shared_memory.session_service,
            )

            planner.close()

    def test_intent_agent_reuses_shared_capabilities_and_constraints(self):
        capabilities = _build_capabilities()
        with (
            patch("planner.planner.Agent", FakeAgent),
            patch("planner.planner.Runner", FakeRunner),
            patch("intent.intent.Agent", FakeAgent),
            patch("intent.intent.Runner", FakeRunner),
        ):
            planner = PlanAgent(_build_sub_agents(), capabilities=capabilities)
            intent = IntentAgent(_build_sub_agents(), planner=planner, capabilities=capabilities)

            self.assertIs(intent.short_term_memory, capabilities.short_term_memory)
            self.assertIs(intent.long_term_memory, capabilities.long_term_memory)
            self.assertIs(intent.knowledgebase, capabilities.knowledgebase)
            self.assertEqual(capabilities.app_name, intent.runner.app_name)
            self.assertIn(
                build_superagent_system_constraints().splitlines()[0],
                intent.agent.instruction,
            )
            self.assertEqual(
                [
                    "submit_plan_task",
                    "fake_web_search",
                    "fake_run_code",
                    "fake_execute_skills",
                ],
                [tool.__name__ for tool in intent.agent.tools],
            )
            self.assertEqual(capabilities.skills, intent.agent.skills)
            self.assertIn("可用 tools：", intent.agent.instruction)
            self.assertIn("先路由、再检索、最后做校验", intent.agent.instruction)
            self.assertIn("适用意图=exact_lookup", intent.agent.instruction)

            intent.close()

    def test_summary_agent_reuses_shared_capabilities(self):
        capabilities = _build_capabilities()
        with (
            patch("summary.summary.Agent", FakeAgent),
            patch("summary.summary.Runner", FakeRunner),
        ):
            summary = SummaryAgent(capabilities=capabilities)

            self.assertIs(summary.short_term_memory, capabilities.short_term_memory)
            self.assertIs(summary.long_term_memory, capabilities.long_term_memory)
            self.assertIs(summary.knowledgebase, capabilities.knowledgebase)
            self.assertIs(
                summary.runner.session_service,
                capabilities.short_term_memory.session_service,
            )
            self.assertIs(summary.runner.memory_service, capabilities.long_term_memory)
            self.assertEqual(capabilities.app_name, summary.runner.app_name)
            self.assertEqual(capabilities.skills, summary.agent.skills)
            self.assertEqual(capabilities.skills_mode, summary.agent.skills_mode)

            summary.close()


if __name__ == "__main__":
    unittest.main()
