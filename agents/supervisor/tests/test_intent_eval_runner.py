from __future__ import annotations

import unittest
from pathlib import Path

from test_support import install_test_stubs

install_test_stubs()

from intent.eval_runner import load_eval_cases, run_eval_cases  # noqa: E402


class IntentEvalRunnerTests(unittest.TestCase):
    def test_default_eval_file_covers_core_enterprise_routes(self):
        path = Path(__file__).resolve().parents[1] / "intent" / "evals" / "tenant_intent_eval.jsonl"
        cases = load_eval_cases(path)

        summary = run_eval_cases(cases)

        self.assertEqual(0, summary["failed"], summary["results"])
        expected_capabilities = {item.expected_capability for item in cases if item.expected_capability}
        self.assertTrue(
            {
                "crm_mcp",
                "ai_search",
                "enterprise_knowledge",
                "file_qa",
                "multimodal",
                "personal_task",
                "code_sandbox",
            }.issubset(expected_capabilities)
        )
        expected_statuses = {item.expected_status for item in cases}
        self.assertIn("need_confirmation", expected_statuses)
        self.assertIn("unsupported", expected_statuses)


if __name__ == "__main__":
    unittest.main()
