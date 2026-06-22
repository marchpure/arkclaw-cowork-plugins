import importlib
import unittest
from types import SimpleNamespace

from test_support import install_test_stubs

install_test_stubs()

query_router_module = importlib.import_module("query_router")
QUERY_INTENT_EXACT_LOOKUP = query_router_module.QUERY_INTENT_EXACT_LOOKUP
QueryIntent = query_router_module.QueryIntent
routing_catalog_module = importlib.import_module("routing_catalog")
build_agent_routing_profiles = routing_catalog_module.build_agent_routing_profiles
build_builtin_tool_profiles = routing_catalog_module.build_builtin_tool_profiles
build_progressive_memory_retrieval_policy = routing_catalog_module.build_progressive_memory_retrieval_policy
format_agent_profiles = routing_catalog_module.format_agent_profiles
format_tool_profiles = routing_catalog_module.format_tool_profiles
select_recommended_agents = routing_catalog_module.select_recommended_agents
select_recommended_tools = routing_catalog_module.select_recommended_tools


class RoutingCatalogTest(unittest.TestCase):
    def test_progressive_memory_policy_mentions_three_stage_retrieval(self):
        policy = build_progressive_memory_retrieval_policy()

        self.assertIn("先索引、再上下文、最后详情", policy)
        self.assertIn("KV / 数据库精确查询", policy)
        self.assertIn("Vector 语义检索", policy)

    def test_builtin_tool_profiles_are_intent_aware(self):
        formatted = format_tool_profiles(build_builtin_tool_profiles())

        self.assertIn("web_search", formatted)
        self.assertIn("run_code", formatted)
        self.assertIn("execute_skills", formatted)
        self.assertIn("适用意图=exact_lookup,semantic_search", formatted)

    def test_agent_profiles_include_summary_agent(self):
        profiles = build_agent_routing_profiles(
            [
                SimpleNamespace(
                    agent_name="kb_agent",
                    description="知识库检索与数据库查询 agent",
                )
            ]
        )
        formatted = format_agent_profiles(profiles)

        self.assertIn("kb_agent", formatted)
        self.assertIn("summary_agent", formatted)

    def test_select_recommended_tools_and_agents(self):
        intent = QueryIntent(type=QUERY_INTENT_EXACT_LOOKUP)
        agents = [
            SimpleNamespace(
                agent_name="kb_agent",
                description="知识库检索与数据库查询 agent",
            ),
            SimpleNamespace(agent_name="writer_agent", description="分析总结 agent"),
        ]

        self.assertEqual(
            ["run_code", "web_search", "execute_skills"],
            select_recommended_tools(intent),
        )
        recommended_agents = select_recommended_agents(intent, agents)
        self.assertIn("kb_agent", recommended_agents)


if __name__ == "__main__":
    unittest.main()
