from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from pydantic import BaseModel, Field
from veadk import Agent, Runner
from veadk.utils.logger import get_logger

from client.app_center_client import (
    AppCenterClient,
    CreateTaskRequest,
    UpdateTaskRequest,
)
from executor.executor import ExecutionRoundResult, Executor
from planner.planner import PlanAgent, SubAgentEndpoint, _BackgroundEventLoop
from text_utils import truncate_text

logger = get_logger(__name__)


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class OrchestratorSettings:
    max_rounds: int = 3
    max_stagnation_rounds: int = 2
    max_result_chars_per_step: int = 1200
    max_completed_steps_in_context: int = 6
    max_failed_steps_in_context: int = 4


def load_orchestrator_settings() -> OrchestratorSettings:
    return OrchestratorSettings(
        max_rounds=max(_env_int("SUPERVISOR_ORCHESTRATOR_MAX_ROUNDS", 3), 1),
        max_stagnation_rounds=max(_env_int("SUPERVISOR_ORCHESTRATOR_MAX_STAGNATION_ROUNDS", 2), 1),
        max_result_chars_per_step=max(_env_int("SUPERVISOR_ORCHESTRATOR_MAX_RESULT_CHARS", 1200), 200),
        max_completed_steps_in_context=max(_env_int("SUPERVISOR_ORCHESTRATOR_MAX_COMPLETED_STEPS", 6), 1),
        max_failed_steps_in_context=max(_env_int("SUPERVISOR_ORCHESTRATOR_MAX_FAILED_STEPS", 4), 1),
    )


class CompletionReport(BaseModel):
    done: bool = False
    reasoning: str = ""
    missing_requirements: list[str] = Field(default_factory=list)
    follow_up_guidance: str = ""


@dataclass
class JournalStep:
    step_id: str
    sub_agent: str = ""
    sub_task_name: str = ""
    task_prompt: str = ""
    result: str = ""
    error_message: str = ""


@dataclass
class TaskJournal:
    task_id: str
    root_goal: str
    round_index: int = 0
    completed_steps: dict[str, JournalStep] = field(default_factory=dict)
    failed_steps: dict[str, JournalStep] = field(default_factory=dict)
    missing_requirements: list[str] = field(default_factory=list)
    last_completion_reason: str = ""
    last_plan_json: str = ""


class SupervisorOrchestrator:
    def __init__(
        self,
        sub_agent_list: list[SubAgentEndpoint],
        *,
        capabilities,
        webhook_url: str = "",
        webhook_url_api_key: str = "",
    ) -> None:
        self.sub_agents = sub_agent_list
        self.capabilities = capabilities
        self.webhook_url = webhook_url
        self.webhook_url_api_key = webhook_url_api_key
        self.settings = load_orchestrator_settings()
        self.task_server_client: AppCenterClient = AppCenterClient()
        self.planner = PlanAgent(sub_agent_list, capabilities=self.capabilities)
        self.verifier_agent = self._build_completion_verifier_agent()
        self.verifier_runner = Runner(
            agent=self.verifier_agent,
            session_service=self.capabilities.short_term_memory.session_service,
            memory_service=self.capabilities.long_term_memory,
            app_name=f"{self.capabilities.app_name}-orchestrator-verifier",
        )
        self._verifier_runner_cache: dict[str, Runner] = {}
        self._runner_loop = _BackgroundEventLoop("supervisor-orchestrator-runner")

    def _build_completion_verifier_instruction(self) -> str:
        return """
你是 Supervisor Orchestrator 的独立完成度校验器。

输出要求：
1. 只输出符合 CompletionReport 的 JSON，不要输出 Markdown、解释或额外字段。
2. 只根据用户原始目标、已完成步骤结果、失败记录和当前缺口判断任务是否真正完成。
3. 如果结果仍然缺少关键事实、关键步骤、最终交付物，done 必须为 false。
4. missing_requirements 只列出仍需补齐的事项；follow_up_guidance 给出下一轮应执行的补救方向。
""".strip()

    def _build_completion_verifier_agent(self, long_term_memory=None):
        long_term_memory = self.capabilities.long_term_memory if long_term_memory is None else long_term_memory
        return Agent(
            name="orchestrator_completion_verifier",
            description="校验多轮 orchestrator 执行后任务是否已经完整完成。",
            instruction=self._build_completion_verifier_instruction(),
            model_extra_config={"response_format": CompletionReport},
            short_term_memory=self.capabilities.short_term_memory,
            long_term_memory=long_term_memory,
            knowledgebase=self.capabilities.knowledgebase,
        )

    def close(self) -> None:
        self.planner.close()
        self._runner_loop.close()

    def create_task(
        self,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
        prompt: str,
    ) -> None:
        req = CreateTaskRequest(
            user_id=user_id,
            account_id=account_id,
            session_id=session_id,
            task_id=task_id,
            prompt=prompt,
            model=os.getenv("MODEL_AGENT_NAME", "unknow"),
            mode="automatic",
            task_name=task_id,
        )
        resp = self.task_server_client.create_task(req)
        logger.info(
            "event=orchestrator.task_created task_id={} account_id={} user_id={} session_id={}",
            task_id,
            account_id,
            user_id,
            session_id,
        )
        logger.debug("event=orchestrator.task_created.response task_id={} response={}", task_id, resp)
        self.task_server_client.update_task(
            UpdateTaskRequest(
                user_id=user_id,
                account_id=account_id,
                session_id=session_id,
                task_id=task_id,
                plan_type="superagent_orchestrator",
                metadata={"runtime_mode": "orchestrator"},
            )
        )

    def run_task_loop(
        self,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
    ) -> None:
        task_payload = self.task_server_client.get_task(account_id, user_id, task_id)
        root_goal = str(task_payload.get("Prompt") or "").strip()
        if not root_goal:
            raise ValueError(f"task {task_id} prompt is empty")

        journal = TaskJournal(task_id=task_id, root_goal=root_goal)
        stagnation_rounds = 0

        for round_index in range(1, self.settings.max_rounds + 1):
            journal.round_index = round_index
            planning_prompt = self._build_round_prompt(journal)
            plan_json = self.planner.generate_plan(
                account_id=account_id,
                user_id=user_id,
                session_id=f"{session_id}:orch:{round_index}",
                task_id=f"{task_id}:orch:{round_index}",
                prompt=planning_prompt,
            )
            prefixed_plan = self._prefix_plan_ids(plan_json, prefix=f"{task_id}_r{round_index}")
            journal.last_plan_json = prefixed_plan
            self._update_round_metadata(
                account_id=account_id,
                user_id=user_id,
                session_id=session_id,
                task_id=task_id,
                journal=journal,
                status="running",
            )

            round_result = self._run_executor_round(
                account_id=account_id,
                user_id=user_id,
                task_id=task_id,
                root_goal=root_goal,
                plan_json=prefixed_plan,
            )
            self._apply_round_result(journal, prefixed_plan, round_result)

            if round_result.results:
                stagnation_rounds = 0
            else:
                stagnation_rounds += 1

            if round_result.failed_steps:
                self._update_round_metadata(
                    account_id=account_id,
                    user_id=user_id,
                    session_id=session_id,
                    task_id=task_id,
                    journal=journal,
                    status="running",
                )
                if stagnation_rounds >= self.settings.max_stagnation_rounds:
                    break
                continue

            completion = self._verify_completion(
                account_id=account_id,
                session_id=session_id,
                user_id=user_id,
                journal=journal,
            )
            journal.last_completion_reason = completion.reasoning
            journal.missing_requirements = list(completion.missing_requirements)
            if completion.done:
                journal.failed_steps.clear()
            self._update_round_metadata(
                account_id=account_id,
                user_id=user_id,
                session_id=session_id,
                task_id=task_id,
                journal=journal,
                status="completed" if completion.done else "running",
            )
            if completion.done:
                return

            if not round_result.results:
                stagnation_rounds += 1
            if stagnation_rounds >= self.settings.max_stagnation_rounds:
                break

        self.task_server_client.update_task(
            UpdateTaskRequest(
                user_id=user_id,
                account_id=account_id,
                session_id=session_id,
                task_id=task_id,
                status="failed",
                metadata=self._build_journal_metadata(journal),
            )
        )

    def _run_executor_round(
        self,
        *,
        account_id: str,
        user_id: str,
        task_id: str,
        root_goal: str,
        plan_json: str,
    ) -> ExecutionRoundResult:
        executor = Executor(
            self.sub_agents,
            webhook_url=self.webhook_url,
            webhook_url_api_key=self.webhook_url_api_key,
        )
        return executor.run_plan_window(
            account_id=account_id,
            user_id=user_id,
            task_id=task_id,
            planning_input=plan_json,
            root_task_prompt=root_goal,
        )

    def _verify_completion(
        self,
        *,
        account_id: str,
        session_id: str,
        user_id: str,
        journal: TaskJournal,
    ) -> CompletionReport:
        prompt = self._build_completion_prompt(journal)
        runner = self._get_verifier_runner_for_account(account_id)
        response = self._runner_loop.run(
            runner.run(
                messages=prompt,
                session_id=f"{session_id}:orch:verify:{journal.round_index}",
                user_id=user_id,
            )
        )
        return CompletionReport.model_validate_json(response)

    def _get_verifier_runner_for_account(self, account_id: str) -> Runner:
        memory_getter = getattr(self.capabilities, "long_term_memory_for_account", None)
        if memory_getter is None:
            return self.verifier_runner
        scoped_memory = memory_getter(account_id)
        if scoped_memory is self.capabilities.long_term_memory:
            return self.verifier_runner

        cache_key = account_id or "__unknown__"
        cache = getattr(self, "_verifier_runner_cache", None)
        if cache is None:
            self._verifier_runner_cache = {}
            cache = self._verifier_runner_cache
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        agent = self._build_completion_verifier_agent(long_term_memory=scoped_memory)
        runner = Runner(
            agent=agent,
            session_service=self.capabilities.short_term_memory.session_service,
            memory_service=scoped_memory,
            app_name=f"{self.capabilities.app_name}-orchestrator-verifier",
        )
        cache[cache_key] = runner
        return runner

    def _build_round_prompt(self, journal: TaskJournal) -> str:
        completed_steps = list(journal.completed_steps.values())[-self.settings.max_completed_steps_in_context :]
        failed_steps = list(journal.failed_steps.values())[-self.settings.max_failed_steps_in_context :]

        sections = [
            "[任务目标]",
            journal.root_goal,
            "",
            "[当前编排模式]",
            "你处于 Orchestrator Loop 多轮执行模式。本轮只规划下一批最关键、最可执行、最容易验证的步骤。",
            "禁止重复规划已经完成的步骤；如上轮失败，请针对失败原因修补计划，而不是原样重试整张 DAG。",
        ]
        if completed_steps:
            sections.extend(["", "[已完成步骤]"])
            for step in completed_steps:
                sections.append(
                    f"- {step.step_id} {step.sub_task_name or step.step_id} ({step.sub_agent})："
                    f"{truncate_text(step.result, self.settings.max_result_chars_per_step)}"
                )
        if failed_steps:
            sections.extend(["", "[失败步骤]"])
            for step in failed_steps:
                sections.append(
                    f"- {step.step_id} {step.sub_task_name or step.step_id} ({step.sub_agent})："
                    f"错误={truncate_text(step.error_message, 240)}；原始任务={truncate_text(step.task_prompt, 300)}"
                )
        if journal.missing_requirements:
            sections.extend(["", "[待补齐事项]"])
            sections.extend(f"- {item}" for item in journal.missing_requirements)
        sections.extend(
            [
                "",
                "[规划要求]",
                "- 只规划当前窗口需要执行的步骤，不要输出与当前轮无关的远期步骤。",
                "- 如已有结果足够支撑最终交付，请只补齐最后的整合/验证步骤。",
                "- 每个步骤都必须可由可用 sub_agent 直接执行，并满足可验证、可恢复、可回溯。",
            ]
        )
        return "\n".join(sections).strip()

    def _build_completion_prompt(self, journal: TaskJournal) -> str:
        sections = [
            "[原始任务目标]",
            journal.root_goal,
            "",
            "[已完成步骤结果]",
        ]
        if journal.completed_steps:
            for step in list(journal.completed_steps.values())[-self.settings.max_completed_steps_in_context :]:
                sections.append(
                    f"- {step.step_id} {step.sub_task_name or step.step_id}: "
                    f"{truncate_text(step.result, self.settings.max_result_chars_per_step)}"
                )
        else:
            sections.append("- 暂无")
        if journal.failed_steps:
            sections.extend(["", "[失败记录]"])
            for step in list(journal.failed_steps.values())[-self.settings.max_failed_steps_in_context :]:
                sections.append(f"- {step.step_id}: {truncate_text(step.error_message, 240)}")
        if journal.missing_requirements:
            sections.extend(["", "[当前缺口]"])
            sections.extend(f"- {item}" for item in journal.missing_requirements)
        return "\n".join(sections).strip()

    def _apply_round_result(
        self,
        journal: TaskJournal,
        plan_json: str,
        round_result: ExecutionRoundResult,
    ) -> None:
        tasks_by_id = self._extract_tasks(plan_json)
        for step_id, result in round_result.results.items():
            task = tasks_by_id.get(step_id, {})
            journal.completed_steps[step_id] = JournalStep(
                step_id=step_id,
                sub_agent=str(task.get("sub_agent", "")),
                sub_task_name=str(task.get("sub_task_name", "")),
                task_prompt=str(task.get("task_prompt", "")),
                result=result,
            )
            journal.failed_steps.pop(step_id, None)

        for step_id in round_result.failed_steps:
            task = tasks_by_id.get(step_id, {})
            journal.failed_steps[step_id] = JournalStep(
                step_id=step_id,
                sub_agent=str(task.get("sub_agent", "")),
                sub_task_name=str(task.get("sub_task_name", "")),
                task_prompt=str(task.get("task_prompt", "")),
                error_message=round_result.error_message or "sub-agent execution failed",
            )

    def _update_round_metadata(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
        journal: TaskJournal,
        status: str,
    ) -> None:
        self.task_server_client.update_task(
            UpdateTaskRequest(
                user_id=user_id,
                account_id=account_id,
                session_id=session_id,
                task_id=task_id,
                plan_type="superagent_orchestrator",
                plan=journal.last_plan_json or None,
                status=status,
                metadata=self._build_journal_metadata(journal),
            )
        )

    def _build_journal_metadata(self, journal: TaskJournal) -> dict[str, str]:
        payload = {
            "runtime_mode": "orchestrator",
            "round_index": str(journal.round_index),
            "completed_steps": str(len(journal.completed_steps)),
            "failed_steps": str(len(journal.failed_steps)),
            "missing_requirements": json.dumps(journal.missing_requirements, ensure_ascii=False),
            "last_completion_reason": truncate_text(journal.last_completion_reason, 400),
        }
        return payload

    def _extract_tasks(self, plan_json: str) -> dict[str, dict]:
        payload = json.loads(plan_json)
        return {str(task.get("sub_task_id")): task for task in payload.get("task_list", []) if isinstance(task, dict)}

    def _prefix_plan_ids(self, plan_json: str, *, prefix: str) -> str:
        payload = json.loads(plan_json)
        task_list = payload.get("task_list", [])
        if not isinstance(task_list, list):
            return plan_json

        id_mapping: dict[str, str] = {}
        for task in task_list:
            if not isinstance(task, dict):
                continue
            original_id = str(task.get("sub_task_id", "")).strip()
            if not original_id:
                continue
            id_mapping[original_id] = f"{prefix}_{original_id}"

        for task in task_list:
            if not isinstance(task, dict):
                continue
            original_id = str(task.get("sub_task_id", "")).strip()
            if original_id in id_mapping:
                task["sub_task_id"] = id_mapping[original_id]
            deps = task.get("deps", [])
            if isinstance(deps, list):
                task["deps"] = [id_mapping.get(str(dep), str(dep)) for dep in deps]
        return json.dumps(payload, ensure_ascii=False)
