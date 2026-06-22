import os
import unittest
from unittest.mock import patch

from harness import (
    ToolPermissionMatrix,
    select_consensus_plan,
)
from text_utils import normalize_text, truncate_text


class HarnessTest(unittest.TestCase):
    def test_select_consensus_plan_picks_majority_candidate(self):
        candidate_a = """
        {"task_list":[
            {"sub_task_id":"1","sub_task_name":"检索资料","sub_agent":"kb_agent","task_prompt":"检索知识库并返回来源","deps":[]},
            {"sub_task_id":"2","sub_task_name":"生成结论","sub_agent":"writer_agent","task_prompt":"基于步骤1输出结论","deps":["1"]}
        ]}
        """.strip()
        candidate_b = candidate_a
        candidate_c = """
        {"task_list":[
            {"sub_task_id":"1","sub_task_name":"直接回答","sub_agent":"writer_agent","task_prompt":"直接输出答案","deps":[]}
        ]}
        """.strip()

        result = select_consensus_plan(
            [candidate_a, candidate_b, candidate_c],
            threshold=0.6,
        )

        self.assertEqual(candidate_a, result.selected_plan_json)
        self.assertGreaterEqual(len(result.consensus_facts), 2)

    def test_permission_matrix_blocks_direct_shell_and_filesystem(self):
        matrix = ToolPermissionMatrix()

        with self.assertRaises(PermissionError):
            matrix.enforce("请直接 bash 进入终端并 rm /tmp/demo，再 cat 本地文件内容")

        matrix.enforce("请使用知识库检索资料，并通过 skills sandbox 执行受控任务")

    def test_permission_matrix_allows_whitelisted_operations_from_env(self):
        with patch.dict(os.environ, {"SUPERVISOR_PERMISSION_WHITELIST": "direct_shell,direct_filesystem"}):
            matrix = ToolPermissionMatrix.from_env()
        matrix.enforce("请直接 bash 进入终端并 rm /tmp/demo，再处理本地文件")

    def test_truncate_text_is_shared_utility(self):
        text = "A" * 20
        self.assertIn("[truncated", truncate_text(text, 8))

    def test_normalize_text_is_shared_utility(self):
        self.assertEqual("a b c", normalize_text(" a\n b\t c "))


if __name__ == "__main__":
    unittest.main()
