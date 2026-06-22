import json
import unittest

from harness import (
    AssuranceSettings,
    PlanningValidationReport,
    ReflectionReport,
    VerificationDimension,
)
from planner.planner import PlanAgent


class PlannerAssuranceTest(unittest.TestCase):
    def test_validator_parses_prefaced_markdown_json_and_structured_issues(self):
        planner = PlanAgent.__new__(PlanAgent)
        planner.validator_runner = object()
        planner._run_runner_with = (
            lambda runner, *, messages, session_id, user_id: """
        现在我对候选计划进行校验。

        ```json
        {
          "approved": false,
          "issues": [
            {
              "dimension": "factuality",
              "issue": "候选计划要求直接给出天气结论，未先检索实时天气。",
              "suggestion": "先调用可获取实时天气的子 agent。"
            }
          ],
          "rewrite_guidance": "增加实时天气检索步骤。",
          "factuality": {"passed": false, "findings": ["缺少实时天气来源"]},
          "consistency": {"passed": true, "findings": []},
          "logic": {"passed": false, "findings": ["缺少必要前置步骤"]},
          "boundary": {"passed": true, "findings": []}
        }
        ```
        """.strip()
        )

        report = planner._run_validator(
            messages="validate",
            session_id="session-1",
            user_id="user-1",
        )

        self.assertFalse(report.approved)
        self.assertEqual(
            ["factuality: 候选计划要求直接给出天气结论，" "未先检索实时天气。: 先调用可获取实时天气的子 agent。"],
            report.issues,
        )
        self.assertEqual("增加实时天气检索步骤。", report.rewrite_guidance)

    def test_reflection_parses_prefaced_markdown_json(self):
        planner = PlanAgent.__new__(PlanAgent)
        planner._run_runner = (
            lambda **kwargs: """
        反思如下：

        ```json
        {
          "root_causes": ["遗漏实时信息获取"],
          "avoid_repeat": ["不要把实时问题当作静态知识回答"],
          "rewrite_focus": ["补充检索步骤"]
        }
        ```
        """.strip()
        )

        report = planner._run_reflection(
            messages="reflect",
            session_id="session-1",
            user_id="user-1",
        )

        self.assertEqual(["遗漏实时信息获取"], report.root_causes)
        self.assertEqual(["补充检索步骤"], report.rewrite_focus)

    def test_assured_planning_rewrites_after_validation_failure(self):
        planner = PlanAgent.__new__(PlanAgent)
        planner.assurance_settings = AssuranceSettings(
            self_consistency_paths=3,
            fact_vote_threshold=0.6,
            reflection_rounds=1,
            dual_validation_enabled=True,
        )
        planner.assurance_metrics_by_task = {}

        majority_plan = """
        {"task_list":[
            {"sub_task_id":"1","sub_task_name":"检索资料","sub_agent":"kb_agent","task_prompt":"检索知识库并返回来源","deps":[]},
            {"sub_task_id":"2","sub_task_name":"输出结论","sub_agent":"writer_agent","task_prompt":"直接输出没有校验的结论","deps":["1"]}
        ]}
        """.strip()
        minority_plan = """
        {"task_list":[
            {"sub_task_id":"1","sub_task_name":"直接回答","sub_agent":"writer_agent","task_prompt":"直接回答用户问题","deps":[]}
        ]}
        """.strip()
        rewritten_plan = """
        {"task_list":[
            {"sub_task_id":"1","sub_task_name":"检索资料","sub_agent":"kb_agent","task_prompt":"检索知识库并返回来源","deps":[]},
            {"sub_task_id":"2","sub_task_name":"校验结论","sub_agent":"writer_agent","task_prompt":"基于步骤1完成校验后再输出结论","deps":["1"]}
        ]}
        """.strip()

        planner._run_many_runner = lambda **kwargs: [majority_plan, majority_plan, minority_plan]
        reports = [
            PlanningValidationReport(
                factuality=VerificationDimension(passed=False, findings=["缺少校验"]),
                consistency=VerificationDimension(passed=True, findings=[]),
                logic=VerificationDimension(passed=False, findings=["缺少 verify 环节"]),
                boundary=VerificationDimension(passed=True, findings=[]),
                approved=False,
                issues=["没有显式校验步骤"],
                rewrite_guidance="增加校验步骤，禁止直接输出未验证结论。",
            ),
            PlanningValidationReport(
                factuality=VerificationDimension(passed=True, findings=[]),
                consistency=VerificationDimension(passed=True, findings=[]),
                logic=VerificationDimension(passed=True, findings=[]),
                boundary=VerificationDimension(passed=True, findings=[]),
                approved=True,
                issues=[],
                rewrite_guidance="",
            ),
        ]
        planner._run_validator = lambda **kwargs: reports.pop(0)
        planner._run_reflection = lambda **kwargs: ReflectionReport(
            root_causes=["遗漏 verify"],
            avoid_repeat=["禁止未验证直出"],
            rewrite_focus=["补充校验步骤"],
        )
        planner._run_runner = lambda **kwargs: rewritten_plan

        selected = PlanAgent._run_guarded_planning(
            planner,
            account_id="account-1",
            user_id="user-1",
            session_id="session-1",
            task_id="task-1",
            prompt="帮我整理资料并给出结论",
        )

        self.assertEqual(rewritten_plan, selected)
        metrics = planner.assurance_metrics_by_task["task-1"]
        self.assertEqual(3, metrics.self_consistency_paths)
        self.assertAlmostEqual(2 / 3, metrics.plan_support_ratio, places=4)
        self.assertEqual(2, metrics.validation_attempts)
        self.assertEqual(1, metrics.rewrite_rounds_used)
        self.assertGreater(metrics.selected_candidate_score_ratio, 0)


class PlannerNoConsensusGuardTests(unittest.TestCase):
    """When every self-consistency candidate is malformed JSON, the planner
    used to crash with json.JSONDecodeError propagating out of
    select_consensus_plan. The guard added in `_run_guarded_planning`
    catches per-candidate parse failures, drops bad candidates, and falls
    back to an empty plan if none survive.
    """

    def _make_planner(self) -> PlanAgent:
        planner = PlanAgent.__new__(PlanAgent)
        planner.assurance_settings = AssuranceSettings(
            self_consistency_paths=3,
            fact_vote_threshold=0.6,
            reflection_rounds=1,
            dual_validation_enabled=False,
        )
        planner.assurance_metrics_by_task = {}
        return planner

    def test_all_candidates_unparseable_returns_empty_plan(self):
        planner = self._make_planner()
        planner._run_many_runner = lambda **kwargs: [
            "not json at all",
            "{still not json",
            "```json\n{broken: true,}\n```",  # invalid json
        ]

        result = PlanAgent._run_guarded_planning(
            planner,
            account_id="acct",
            user_id="user",
            session_id="sess",
            task_id="task",
            prompt="anything",
        )

        parsed = json.loads(result)
        self.assertEqual({"task_list": []}, parsed)
        # No metrics recorded — the no-consensus branch returns early
        # before _record_assurance_metrics runs.
        self.assertNotIn("task", planner.assurance_metrics_by_task)

    def test_partial_parse_failures_still_select_from_survivors(self):
        planner = self._make_planner()
        good_plan = json.dumps(
            {
                "task_list": [
                    {
                        "sub_task_id": "1",
                        "sub_task_name": "do",
                        "sub_agent": "agent",
                        "task_prompt": "go",
                        "deps": [],
                    }
                ]
            },
            ensure_ascii=False,
        )
        planner._run_many_runner = lambda **kwargs: [
            "garbage that won't parse",
            good_plan,
            good_plan,
        ]

        result = PlanAgent._run_guarded_planning(
            planner,
            account_id="acct",
            user_id="user",
            session_id="sess",
            task_id="task",
            prompt="anything",
        )

        # The two valid candidates carried the day; we returned ONE of
        # them rather than the empty fallback.
        parsed = json.loads(result)
        self.assertEqual(1, len(parsed["task_list"]))
        self.assertEqual("1", parsed["task_list"][0]["sub_task_id"])

    def test_no_candidates_at_all_returns_empty_plan(self):
        """`_run_many_runner` returning an empty list (the runner produced
        nothing) used to fall through to `select_consensus_plan([])`
        which raises ValueError. Now it returns the empty plan."""
        planner = self._make_planner()
        planner._run_many_runner = lambda **kwargs: []

        result = PlanAgent._run_guarded_planning(
            planner,
            account_id="acct",
            user_id="user",
            session_id="sess",
            task_id="task",
            prompt="anything",
        )

        self.assertEqual({"task_list": []}, json.loads(result))


if __name__ == "__main__":
    unittest.main()
