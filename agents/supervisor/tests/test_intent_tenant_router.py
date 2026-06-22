import asyncio
import unittest
from concurrent.futures import Future
from types import SimpleNamespace

from test_support import install_test_stubs

install_test_stubs()

from capability_registry import CapabilityDescriptor, CapabilityRegistry, CapabilityType  # noqa: E402

from intent.grounding import IntentGrounder  # noqa: E402
from intent.intent import IntentAgent  # noqa: E402
from intent.router import TenantIntentRouter  # noqa: E402
from intent.schemas import GroundingStatus, IntentDecision, IntentType  # noqa: E402
from intent.tenant_context import TenantIntentContextLoader  # noqa: E402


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


def build_registry() -> CapabilityRegistry:
    return CapabilityRegistry(
        [
            CapabilityDescriptor(
                name="crm_mcp",
                type=CapabilityType.MCP,
                description="CRM customer and contract tools",
            ),
            CapabilityDescriptor(
                name="ai_search",
                type=CapabilityType.AI_SEARCH,
                description="AI search",
            ),
            CapabilityDescriptor(
                name="file_qa",
                type=CapabilityType.FILE_QA,
                description="file qa",
            ),
        ]
    )


class TenantIntentRouterTest(unittest.TestCase):
    def test_tenant_context_filters_enabled_capabilities(self):
        loader = TenantIntentContextLoader(
            build_registry(),
            config={
                "accounts": {
                    "account-1": {
                        "enabled_capabilities": ["crm_mcp"],
                        "business_glossary": {"客户": "crm_mcp"},
                    }
                }
            },
        )

        context = loader.load(account_id="account-1", user_id="user-1")

        self.assertEqual({"crm_mcp"}, context.capability_names())
        self.assertEqual("crm_mcp", context.business_glossary["客户"])

    def test_router_uses_tenant_glossary_to_pick_capability(self):
        loader = TenantIntentContextLoader(
            build_registry(),
            config={
                "accounts": {
                    "account-1": {
                        "enabled_capabilities": ["crm_mcp"],
                        "business_glossary": {"客户": "crm_mcp"},
                    }
                }
            },
        )
        router = TenantIntentRouter(loader)

        grounded = router.route(
            prompt="查一下张三这个客户最近的合同",
            account_id="account-1",
            user_id="user-1",
        )

        self.assertEqual(GroundingStatus.ALLOWED, grounded.status)
        self.assertEqual(IntentType.PLAN, grounded.decision.intent_type)
        self.assertEqual("crm_mcp", grounded.allowed_capabilities[0].name)
        self.assertEqual(["客户"], grounded.decision.tenant_terms)

    def test_router_routes_to_file_qa_when_prompt_mentions_uploaded_filename(self):
        """Without explicit '文件 / 文档' keywords, a prompt like
        '解读下 supplier_contract.pdf' should still route to file_qa
        when the user actually has supplier_contract.pdf uploaded.
        Previous behaviour fell back to direct_answer → the LLM had no
        file context and gave a useless reply."""
        loader = TenantIntentContextLoader(build_registry())
        provider_called_with: list[tuple[str, str]] = []

        def _files(account_id: str, user_id: str) -> list[str]:
            provider_called_with.append((account_id, user_id))
            return ["supplier_contract.pdf", "release_notes_v3_2.md"]

        router = TenantIntentRouter(
            context_loader=loader,
            file_name_provider=_files,
        )
        grounded = router.route(
            prompt="解读下 supplier_contract.pdf",
            account_id="account-1",
            user_id="alice",
        )
        self.assertEqual(IntentType.FILE_QA, grounded.decision.intent_type)
        self.assertEqual(("account-1", "alice"), provider_called_with[0])

    def test_router_stem_match_also_routes_to_file_qa(self):
        loader = TenantIntentContextLoader(build_registry())
        router = TenantIntentRouter(
            context_loader=loader,
            file_name_provider=lambda *_: ["release_notes_v3_2.md"],
        )
        grounded = router.route(
            prompt="release_notes_v3_2 里面 SLA 是怎么定的？",
            account_id="account-1",
            user_id="alice",
        )
        self.assertEqual(IntentType.FILE_QA, grounded.decision.intent_type)

    def test_router_short_stem_does_not_match(self):
        """A 1-2 char stem (e.g. 'a.pdf' → stem 'a') shouldn't make
        every prompt containing the letter 'a' route to file_qa.
        Keep stem matching at >= 3 chars."""
        loader = TenantIntentContextLoader(build_registry())
        router = TenantIntentRouter(
            context_loader=loader,
            file_name_provider=lambda *_: ["a.pdf"],
        )
        grounded = router.route(prompt="how are you today")
        self.assertEqual(IntentType.DIRECT_ANSWER, grounded.decision.intent_type)

    def test_router_with_no_provider_behaves_like_before(self):
        """Existing call sites don't pass a file_name_provider; the
        router must keep its legacy keyword-only routing."""
        loader = TenantIntentContextLoader(build_registry())
        router = TenantIntentRouter(context_loader=loader)
        # Use a filename WITHOUT a FILE_QA keyword (no .pdf, no 文件, etc.)
        # so the keyword path can't cover for us. Stem-mention alone
        # must NOT trigger file_qa when there's no file_name_provider.
        grounded = router.route(prompt="解读下 supplier_contract_2026 这个内容")
        self.assertEqual(IntentType.DIRECT_ANSWER, grounded.decision.intent_type)

    def test_router_provider_exception_falls_back_to_keyword_routing(self):
        loader = TenantIntentContextLoader(build_registry())

        def _boom(*_):
            raise RuntimeError("metadata store unavailable")

        router = TenantIntentRouter(
            context_loader=loader,
            file_name_provider=_boom,
        )
        # Provider blew up → routing falls through to keyword check.
        # Use a prompt with no FILE_QA keyword so we test the actual
        # fallback rather than the keyword path silently winning.
        grounded = router.route(prompt="解读下 supplier_contract_2026 这个内容")
        self.assertEqual(IntentType.DIRECT_ANSWER, grounded.decision.intent_type)

    def test_grounder_blocks_unavailable_capability(self):
        loader = TenantIntentContextLoader(
            build_registry(),
            config={"accounts": {"account-1": {"enabled_capabilities": ["ai_search"]}}},
        )
        context = loader.load(account_id="account-1", user_id="user-1")
        decision = IntentDecision(
            intent_type=IntentType.PLAN,
            confidence=0.9,
            capability_candidates=[
                {
                    "name": "crm_mcp",
                    "type": "mcp",
                    "reason": "query customer",
                }
            ],
        )

        grounded = IntentGrounder().ground(decision, context)

        self.assertEqual(GroundingStatus.UNSUPPORTED, grounded.status)
        self.assertIn("crm_mcp", grounded.blocked_reasons[0])

    def test_same_query_is_grounded_against_each_account_id_independently(self):
        loader = TenantIntentContextLoader(
            build_registry(),
            config={
                "accounts": {
                    "account-a": {
                        "enabled_capabilities": ["crm_mcp"],
                        "business_glossary": {"客户": "crm_mcp"},
                    },
                    "account-b": {
                        "enabled_capabilities": ["ai_search"],
                        "business_glossary": {"客户": "crm_mcp"},
                    },
                }
            },
        )
        router = TenantIntentRouter(loader)

        account_a_grounded = router.route(
            prompt="查一下这个客户最近的合同",
            account_id="account-a",
            user_id="user-1",
        )
        account_b_grounded = router.route(
            prompt="查一下这个客户最近的合同",
            account_id="account-b",
            user_id="user-1",
        )

        self.assertEqual(GroundingStatus.ALLOWED, account_a_grounded.status)
        self.assertEqual("crm_mcp", account_a_grounded.allowed_capabilities[0].name)
        self.assertEqual(GroundingStatus.UNSUPPORTED, account_b_grounded.status)
        self.assertIn("crm_mcp", account_b_grounded.blocked_reasons[0])

    def test_submit_plan_task_stores_grounded_intent_state(self):
        loader = TenantIntentContextLoader(
            build_registry(),
            config={"accounts": {"account-1": {"enabled_capabilities": ["ai_search"]}}},
        )
        intent_agent = IntentAgent.__new__(IntentAgent)
        intent_agent.intent_router = TenantIntentRouter(loader)
        intent_agent.planner = FakePlanner()
        intent_agent.plan_executor = FakePlanExecutor()
        intent_agent._pending_futures = set()
        callback_context = SimpleNamespace(
            user_id="user-1",
            session=SimpleNamespace(id="session-1"),
            user_content=SimpleNamespace(parts=[SimpleNamespace(text="搜索今天的 AI 新闻")]),
            state={"accountId": "account-1"},
        )

        result = asyncio.run(intent_agent.submit_plan_task(callback_context))

        self.assertIn("task_id", result)
        grounding = callback_context.state["intent_grounding"]
        self.assertEqual("allowed", grounding["status"])
        self.assertEqual("search", grounding["decision"]["intent_type"])
        self.assertEqual("ai_search", grounding["allowed_capabilities"][0]["name"])

    def test_submit_plan_task_blocks_unsupported_grounding(self):
        loader = TenantIntentContextLoader(
            build_registry(),
            config={
                "accounts": {
                    "account-1": {
                        "enabled_capabilities": ["ai_search"],
                        "business_glossary": {"客户": "crm_mcp"},
                    }
                }
            },
        )
        plan_executor = FakePlanExecutor()
        intent_agent = IntentAgent.__new__(IntentAgent)
        intent_agent.intent_router = TenantIntentRouter(loader)
        intent_agent.planner = FakePlanner()
        intent_agent.plan_executor = plan_executor
        intent_agent._pending_futures = set()
        callback_context = SimpleNamespace(
            user_id="user-1",
            session=SimpleNamespace(id="session-1"),
            user_content=SimpleNamespace(parts=[SimpleNamespace(text="查一下这个客户最近的合同")]),
            state={"accountId": "account-1"},
        )

        result = asyncio.run(intent_agent.submit_plan_task(callback_context))

        self.assertEqual("unsupported", result["status"])
        self.assertEqual([], plan_executor.submissions)
        grounding = callback_context.state["intent_grounding"]
        self.assertEqual("unsupported", grounding["status"])


if __name__ == "__main__":
    unittest.main()
