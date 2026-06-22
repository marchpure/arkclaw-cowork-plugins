from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from account import resolve_account_id
from text_utils import normalize_text, truncate_text


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class ContextBudget:
    max_dependency_count: int = 6
    max_chars_per_dependency: int = 1600
    max_total_dependency_chars: int = 6000
    max_verified_facts_per_step: int = 4
    max_summary_chars_per_step: int = 240
    max_trace_chars_per_step: int = 320
    max_total_chars: int = 1800


def load_context_budget() -> ContextBudget:
    return ContextBudget(
        max_dependency_count=_env_int("SUPERVISOR_CONTEXT_MAX_DEPENDENCIES", 6),
        max_chars_per_dependency=_env_int("SUPERVISOR_CONTEXT_MAX_CHARS_PER_DEP", 1600),
        max_total_dependency_chars=_env_int("SUPERVISOR_CONTEXT_MAX_TOTAL_DEP_CHARS", 6000),
        max_verified_facts_per_step=max(_env_int("SUPERVISOR_CONTEXT_MAX_VERIFIED_FACTS", 4), 1),
        max_summary_chars_per_step=max(_env_int("SUPERVISOR_CONTEXT_MAX_SUMMARY_CHARS", 240), 80),
        max_trace_chars_per_step=max(_env_int("SUPERVISOR_CONTEXT_MAX_TRACE_CHARS", 320), 80),
        max_total_chars=max(_env_int("SUPERVISOR_CONTEXT_MAX_TOTAL_CHARS", 1800), 400),
    )


def build_task_anchor(
    *,
    original_prompt: str,
    task_id: str = "",
    session_id: str = "",
    user_id: str = "",
    account_id: str = "",
) -> str:
    account_id = resolve_account_id(account_id)
    sections = ["[不可变任务锚点]"]
    if task_id:
        sections.append(f"- task_id: {task_id}")
    if session_id:
        sections.append(f"- session_id: {session_id}")
    if user_id:
        sections.append(f"- user_id: {user_id}")
    if account_id:
        sections.append(f"- account_id: {account_id}")
    sections.append("原始用户目标：")
    sections.append(normalize_text(original_prompt))
    return "\n".join(sections).strip()


def build_planning_prompt(
    *,
    original_prompt: str,
    task_id: str,
    session_id: str,
    user_id: str,
    account_id: str,
) -> str:
    task_anchor = build_task_anchor(
        original_prompt=original_prompt,
        task_id=task_id,
        session_id=session_id,
        user_id=user_id,
        account_id=account_id,
    )
    return (
        f"{task_anchor}\n\n"
        "[当前目标]\n"
        "请基于不可变任务锚点进行任务拆解，输出可执行的 DAG 计划。"
        "禁止偏离原始目标，禁止重复规划已经完成的步骤，"
        "优先复用可并行的子任务。\n\n"
        "[规划要求]\n"
        "- 优先保留用户原始目标、关键约束、范围、输出格式和成功标准。\n"
        "- 缺失信息仅做最小合理假设，并明确体现在 task_prompt 中。\n"
        "- 对多步骤任务，明确依赖关系；对可并行任务，保持 deps 为空。\n"
        "- 每个子任务必须可直接交给对应 sub_agent 执行。"
    ).strip()


def build_dependency_context(
    *,
    deps: list[str],
    task_results: dict[str, str],
    budget: ContextBudget | None = None,
) -> str:
    if not deps:
        return ""

    budget = budget or load_context_budget()
    selected_deps = deps[-budget.max_dependency_count :]
    sections = ["[上游执行上下文]"]
    remaining_chars = budget.max_total_dependency_chars

    for dep in selected_deps:
        dep_result = task_results.get(dep, "").strip()
        if not dep_result:
            sections.append(f"- 步骤 {dep}：无可用结果")
            continue

        dep_budget = min(budget.max_chars_per_dependency, remaining_chars)
        if dep_budget <= 0:
            sections.append("- 其余上游结果因上下文预算限制被省略，请按已有结果继续执行。")
            break

        summarized = truncate_text(dep_result, dep_budget)
        remaining_chars -= len(summarized)
        sections.append(f"步骤 {dep} 的执行结果：\n{summarized}")

    omitted_count = len(deps) - len(selected_deps)
    if omitted_count > 0:
        sections.append(
            f"- 另有 {omitted_count} 个更早的依赖结果已省略；如确有必要，请基于当前锚点和已保留结果继续执行。"
        )

    return "\n\n".join(sections).strip()


def build_subtask_message(
    *,
    root_goal: str,
    step_id: str,
    subtask_name: str,
    subtask_prompt: str,
    dependency_context: str,
) -> str:
    sections = [
        build_task_anchor(original_prompt=root_goal),
        "[当前执行步骤]",
        f"- step_id: {step_id}",
        f"- step_name: {subtask_name or step_id}",
        "执行指令：",
        normalize_text(subtask_prompt),
    ]

    if dependency_context:
        sections.extend(["", dependency_context])

    sections.extend(
        [
            "",
            "[执行约束]",
            "- 请直接完成当前步骤，不要重复执行已在上游完成的工作。",
            "- 若引用上游结果，请以保留的上下文为准，不要臆造缺失内容。",
            "- 返回当前步骤最有帮助的结果；优先给出结构化、可复用、可继续下游处理的输出。",
        ]
    )
    return "\n".join(sections).strip()


def _split_sentences(text: str) -> list[str]:
    normalized = re.sub(r"\s+", " ", text.strip())
    if not normalized:
        return []
    return [item.strip() for item in re.split(r"(?<=[。！？.!?])\s+|\n+", normalized) if item.strip()]


def extract_verifiable_facts(text: str, *, limit: int) -> list[str]:
    source_markers = (
        "来源",
        "source",
        "http://",
        "https://",
        "artifact",
        "依据",
        "证据",
        "步骤",
        "idriver",
    )
    facts: list[str] = []
    for sentence in _split_sentences(text):
        lowered = sentence.lower()
        if any(marker in lowered for marker in source_markers):
            facts.append(sentence)
        if len(facts) >= limit:
            break
    return facts


def summarize_non_core(text: str, *, limit: int) -> str:
    sentences = _split_sentences(text)
    if not sentences:
        return ""
    summary = " ".join(sentences[:2])
    return truncate_text(summary, limit)


@dataclass
class StepMemoryRecord:
    step_id: str
    task_prompt: str
    verified_facts: list[str] = field(default_factory=list)
    summary: str = ""
    trace_excerpt: str = ""


class ExecutionMemoryStore:
    def __init__(self, budget: ContextBudget | None = None):
        self.budget = budget or load_context_budget()
        self.records: dict[str, StepMemoryRecord] = {}

    def record_step(self, *, step_id: str, task_prompt: str, result: str) -> StepMemoryRecord:
        record = StepMemoryRecord(
            step_id=step_id,
            task_prompt=task_prompt,
            verified_facts=extract_verifiable_facts(
                result,
                limit=self.budget.max_verified_facts_per_step,
            ),
            summary=summarize_non_core(
                result,
                limit=self.budget.max_summary_chars_per_step,
            ),
            trace_excerpt=truncate_text(
                result,
                self.budget.max_trace_chars_per_step,
            ),
        )
        self.records[step_id] = record
        return record

    def build_execution_memory_context(
        self,
        *,
        deps: list[str],
        root_task_prompt: str,
        current_task_prompt: str,
    ) -> str:
        sections: list[str] = []
        if root_task_prompt.strip():
            sections.extend(
                [
                    "[不可变任务锚点]",
                    "原始用户目标：",
                    truncate_text(root_task_prompt, 480),
                ]
            )

        sections.extend(["", "[当前步骤]", current_task_prompt.strip()])

        for dep in deps:
            record = self.records.get(dep)
            if record is None:
                continue
            if record.verified_facts:
                sections.extend(["", f"[已验证事实] {dep}"])
                sections.extend(f"- {fact}" for fact in record.verified_facts)
            if record.summary:
                sections.extend(["", f"[摘要记忆] {dep}", record.summary])
            if record.trace_excerpt:
                sections.extend(["", f"[回溯轨迹] {dep}", record.trace_excerpt])

        context = "\n".join(item for item in sections if item is not None).strip()
        return truncate_text(context, self.budget.max_total_chars)
