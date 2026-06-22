import importlib
import unittest

from test_support import install_test_stubs

install_test_stubs()

query_router_module = importlib.import_module("query_router")
QUERY_INTENT_EXACT_LOOKUP = query_router_module.QUERY_INTENT_EXACT_LOOKUP
QUERY_INTENT_SEMANTIC_SEARCH = query_router_module.QUERY_INTENT_SEMANTIC_SEARCH
QUERY_STRATEGY_KV_EXACT_LOOKUP = query_router_module.QUERY_STRATEGY_KV_EXACT_LOOKUP
QUERY_STRATEGY_VECTOR_SEMANTIC_SEARCH = query_router_module.QUERY_STRATEGY_VECTOR_SEMANTIC_SEARCH
QueryIntent = query_router_module.QueryIntent
QueryIntentRouter = query_router_module.QueryIntentRouter
build_routed_prompt = query_router_module.build_routed_prompt


class QueryIntentRouterTest(unittest.TestCase):
    def test_classify_exact_lookup_for_code_like_query(self):
        router = QueryIntentRouter()

        intent = router.classify('请精确查询函数名 "build_task_anchor" 的定义位置')

        self.assertEqual(QUERY_INTENT_EXACT_LOOKUP, intent.type)
        self.assertEqual(QUERY_STRATEGY_KV_EXACT_LOOKUP, intent.retrieval_strategy)
        self.assertTrue(intent.verification_required)
        self.assertIn("quoted_term", intent.signals)

    def test_classify_semantic_search_for_open_question(self):
        router = QueryIntentRouter()

        intent = router.classify("帮我分析这个模块为什么容易出现上下文漂移，以及应该怎么优化")

        self.assertEqual(QUERY_INTENT_SEMANTIC_SEARCH, intent.type)
        self.assertEqual(QUERY_STRATEGY_VECTOR_SEMANTIC_SEARCH, intent.retrieval_strategy)
        self.assertTrue(intent.signals)

    def test_build_routed_prompt_includes_intent_block(self):
        prompt = build_routed_prompt(
            "查询 build_task_anchor 的定义",
            QueryIntent(
                type=QUERY_INTENT_EXACT_LOOKUP,
                retrieval_strategy=QUERY_STRATEGY_KV_EXACT_LOOKUP,
                verification_required=True,
                reason="matched exact lookup signals",
                signals=["quoted_term", "exact_lookup_language"],
            ),
        )

        self.assertIn("[QueryRouter]", prompt)
        self.assertIn("type: exact_lookup", prompt)
        self.assertIn("retrieval_strategy: kv_exact_lookup", prompt)
        self.assertIn("verification_required: true", prompt)
        self.assertIn("先路由、再检索、最后做校验", prompt)
        self.assertIn("[OriginalUserRequest]", prompt)


if __name__ == "__main__":
    unittest.main()
