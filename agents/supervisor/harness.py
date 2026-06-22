from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator

from account import resolve_account_id
from text_utils import normalize_text, truncate_text


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    return int(raw)


def _env_float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    return float(raw)


def _env_flag(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class AssuranceSettings:
    self_consistency_paths: int = 5
    fact_vote_threshold: float = 0.6
    reflection_rounds: int = 2
    dual_validation_enabled: bool = True


def load_assurance_settings() -> AssuranceSettings:
    paths = min(max(_env_int("SUPERVISOR_SELF_CONSISTENCY_PATHS", 5), 1), 10)
    threshold = min(max(_env_float("SUPERVISOR_FACT_VOTE_THRESHOLD", 0.6), 0.1), 1.0)
    reflection_rounds = min(max(_env_int("SUPERVISOR_REFLECTION_ROUNDS", 2), 0), 4)
    return AssuranceSettings(
        self_consistency_paths=paths,
        fact_vote_threshold=threshold,
        reflection_rounds=reflection_rounds,
        dual_validation_enabled=_env_flag("SUPERVISOR_ENABLE_DUAL_VALIDATION", True),
    )


class VerificationDimension(BaseModel):
    passed: bool = False
    findings: list[str] = Field(default_factory=list)


class PlanningValidationReport(BaseModel):
    factuality: VerificationDimension = Field(default_factory=VerificationDimension)
    consistency: VerificationDimension = Field(default_factory=VerificationDimension)
    logic: VerificationDimension = Field(default_factory=VerificationDimension)
    boundary: VerificationDimension = Field(default_factory=VerificationDimension)
    approved: bool = False
    issues: list[str] = Field(default_factory=list)
    rewrite_guidance: str = ""

    @field_validator("issues", mode="before")
    @classmethod
    def _normalize_issues(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict):
            value = [value]
        if not isinstance(value, list):
            return [str(value)]

        normalized: list[str] = []
        for item in value:
            if isinstance(item, str):
                normalized.append(item)
                continue
            if not isinstance(item, dict):
                normalized.append(str(item))
                continue

            dimension = item.get("dimension") or item.get("category")
            detail = (
                item.get("issue")
                or item.get("finding")
                or item.get("findings")
                or item.get("message")
                or item.get("description")
                or item.get("detail")
                or item.get("problem")
                or item.get("reason")
            )
            guidance = item.get("suggestion") or item.get("recommendation") or item.get("rewrite_guidance")
            parts = [
                str(part).strip() for part in (dimension, detail, guidance) if part is not None and str(part).strip()
            ]
            normalized.append(": ".join(parts) if parts else json.dumps(item, ensure_ascii=False, sort_keys=True))

        return normalized


class ReflectionReport(BaseModel):
    root_causes: list[str] = Field(default_factory=list)
    avoid_repeat: list[str] = Field(default_factory=list)
    rewrite_focus: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class ConsensusCandidate:
    index: int
    plan_json: str
    facts: frozenset[str]
    score: int


@dataclass(frozen=True)
class SelfConsistencyResult:
    selected_plan_json: str
    consensus_facts: list[str]
    candidates: list[ConsensusCandidate]
    threshold: float


@dataclass(frozen=True)
class AssuranceMetrics:
    self_consistency_paths: int
    plan_support_ratio: float
    consensus_fact_ratio: float
    selected_candidate_score_ratio: float
    validation_attempts: int
    validation_pass_rate: float
    rewrite_rounds_used: int


def build_task_anchor(
    *,
    task_id: str,
    session_id: str,
    user_id: str,
    account_id: str,
    original_prompt: str,
) -> str:
    account_id = resolve_account_id(account_id)
    return (
        "[不可变任务锚点]\n"
        f"- task_id: {task_id}\n"
        f"- session_id: {session_id}\n"
        f"- user_id: {user_id}\n"
        f"- account_id: {account_id}\n"
        "原始用户目标：\n"
        f"{original_prompt.strip()}"
    ).strip()


def build_self_consistency_prompt(
    *,
    task_anchor: str,
    path_index: int,
    total_paths: int,
) -> str:
    return (
        f"{task_anchor}\n\n"
        "[规划模式]\n"
        f"你正在生成第 {path_index}/{total_paths} 条独立规划路径。"
        "这条路径必须独立思考，不要复述其他路径，不要假设未验证事实。\n\n"
        "[执行原则]\n"
        "1. 严格遵守 Read -> Plan -> Write -> Verify 的工具优先流程。\n"
        "2. 无法通过工具、知识库、记忆或上游结果验证的内容，禁止写成确定性结论。\n"
        "3. 需要系统级操作时，只能规划为 skills sandbox / 远程 "
        "agent 执行，不得要求 SuperAgent 直接访问文件系统、Shell "
        "或底层系统资源。\n"
        "4. 尽量拆成原子步骤；每一步都必须可执行、可验证、可回溯。\n\n"
        "[当前目标]\n"
        "请基于不可变任务锚点进行任务拆解，输出可执行的 DAG 计划。"
        "禁止偏离原始目标，禁止重复规划已经完成的步骤，"
        "优先复用可并行的子任务。"
    ).strip()


def build_validation_prompt(
    *,
    task_anchor: str,
    candidate_plan_json: str,
    consensus_facts: list[str],
) -> str:
    consensus_block = "\n".join(f"- {fact}" for fact in consensus_facts) or "- 无共识事实"
    return (
        f"{task_anchor}\n\n"
        "[候选计划]\n"
        f"{truncate_text(candidate_plan_json, 6000)}\n\n"
        "[多路径共识事实]\n"
        f"{truncate_text(consensus_block, 2000)}\n\n"
        "[校验要求]\n"
        "你是独立校验模型，只能输出符合 PlanningValidationReport 的 JSON。\n"
        "必须分别检查 factuality、一致性 consistency、逻辑性 logic、边界性 boundary。\n"
        "如果候选计划包含未验证事实、逻辑跳步、越权操作、与锚点冲突或与共识事实明显矛盾，approved 必须为 false。\n"
        "issues 必须列出具体问题；rewrite_guidance 必须给出可执行改写建议。"
    ).strip()


def build_reflection_prompt(
    *,
    task_anchor: str,
    candidate_plan_json: str,
    report: PlanningValidationReport,
    round_index: int,
    total_rounds: int,
) -> str:
    return (
        f"{task_anchor}\n\n"
        f"[当前候选计划]\n{truncate_text(candidate_plan_json, 6000)}\n\n"
        "[校验报告]\n"
        f"{truncate_text(report.model_dump_json(ensure_ascii=False), 3000)}\n\n"
        f"[反思轮次]\n第 {round_index}/{total_rounds} 轮\n\n"
        "请先独立反思该计划为什么会失败、哪些错误最可能重复出现、改写时必须优先修正什么。"
        "只输出符合 ReflectionReport 的 JSON。"
    ).strip()


def build_rewrite_prompt(
    *,
    task_anchor: str,
    candidate_plan_json: str,
    report: PlanningValidationReport,
    reflection: ReflectionReport,
) -> str:
    return (
        f"{task_anchor}\n\n"
        f"[待改写计划]\n{truncate_text(candidate_plan_json, 6000)}\n\n"
        "[校验报告]\n"
        f"{truncate_text(report.model_dump_json(ensure_ascii=False), 3000)}\n\n"
        "[反思结论]\n"
        f"{truncate_text(reflection.model_dump_json(ensure_ascii=False), 3000)}\n\n"
        "请据此重写任务计划，只输出符合 PlanningResult 的 JSON，不要输出解释。"
    ).strip()


def _normalize_text(value: str) -> str:
    return normalize_text(value).lower()


def _task_signature(task: dict[str, Any]) -> str:
    name = _normalize_text(str(task.get("sub_task_name", "")))
    agent = _normalize_text(str(task.get("sub_agent", "")))
    deps = ",".join(sorted(str(dep) for dep in task.get("deps", [])))
    prompt = _normalize_text(str(task.get("task_prompt", "")))[:96]
    return f"name={name}|agent={agent}|deps={deps}|prompt={prompt}"


def extract_plan_atomic_facts(plan_json: str) -> frozenset[str]:
    payload = json.loads(plan_json)
    task_list = payload.get("task_list", [])
    facts: set[str] = {f"task_count={len(task_list)}"}
    for index, task in enumerate(task_list, start=1):
        facts.add(f"step[{index}]::{_task_signature(task)}")
    return frozenset(facts)


def select_consensus_plan(
    candidate_plan_jsons: list[str],
    *,
    threshold: float,
) -> SelfConsistencyResult:
    if not candidate_plan_jsons:
        raise ValueError("candidate_plan_jsons cannot be empty.")

    fact_counts: dict[str, int] = {}
    candidate_facts: list[frozenset[str]] = []
    for plan_json in candidate_plan_jsons:
        facts = extract_plan_atomic_facts(plan_json)
        candidate_facts.append(facts)
        for fact in facts:
            fact_counts[fact] = fact_counts.get(fact, 0) + 1

    min_votes = max(1, int(len(candidate_plan_jsons) * threshold + 0.999999))
    consensus_facts = sorted(fact for fact, count in fact_counts.items() if count >= min_votes)

    candidates: list[ConsensusCandidate] = []
    for index, plan_json in enumerate(candidate_plan_jsons):
        score = sum(1 for fact in candidate_facts[index] if fact in consensus_facts)
        candidates.append(
            ConsensusCandidate(
                index=index,
                plan_json=plan_json,
                facts=candidate_facts[index],
                score=score,
            )
        )

    selected = max(candidates, key=lambda item: (item.score, -item.index))
    return SelfConsistencyResult(
        selected_plan_json=selected.plan_json,
        consensus_facts=consensus_facts,
        candidates=candidates,
        threshold=threshold,
    )


class PermissionLevel(str, Enum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


@dataclass(frozen=True)
class PermissionDecision:
    operation: str
    level: PermissionLevel
    reason: str


@dataclass(frozen=True)
class ToolPermissionMatrix:
    rules: dict[str, PermissionLevel] = field(
        default_factory=lambda: {
            "knowledge_lookup": PermissionLevel.ALLOW,
            "memory_write": PermissionLevel.ALLOW,
            "skills_sandbox": PermissionLevel.ALLOW,
            "direct_filesystem": PermissionLevel.DENY,
            "direct_shell": PermissionLevel.DENY,
            "system_resource": PermissionLevel.DENY,
        }
    )

    @classmethod
    def from_env(cls) -> "ToolPermissionMatrix":
        matrix = cls()
        whitelist_raw = (os.getenv("SUPERVISOR_PERMISSION_WHITELIST") or "").strip()
        if not whitelist_raw:
            return matrix
        for item in whitelist_raw.split(","):
            operation = item.strip()
            if operation and operation in matrix.rules:
                matrix.rules[operation] = PermissionLevel.ALLOW
        return matrix

    def inspect(self, prompt: str) -> list[PermissionDecision]:
        lowered = prompt.lower()
        decisions: list[PermissionDecision] = []

        def _match(operation: str, terms: list[str], reason: str) -> None:
            if any(term in lowered for term in terms):
                decisions.append(
                    PermissionDecision(
                        operation=operation,
                        level=self.rules.get(operation, PermissionLevel.ASK),
                        reason=reason,
                    )
                )

        _match(
            "knowledge_lookup",
            ["知识库", "knowledge", "viking", "检索"],
            "使用知识能力检索事实。",
        )
        _match("memory_write", ["记忆", "memory"], "写入或读取会话/长期记忆。")
        _match(
            "skills_sandbox",
            ["skills sandbox", "execute_skills", "技能沙箱", "sandbox"],
            "通过受控 sandbox 执行系统动作。",
        )
        _match(
            "direct_filesystem",
            [
                "本地文件",
                "file system",
                "filesystem",
                "读文件",
                "写文件",
                "删除文件",
                "chmod",
                "mkdir",
                "rm -",
                "rm /",
            ],
            "SuperAgent 禁止直接访问本地文件系统。",
        )
        _match(
            "direct_shell",
            ["bash", "shell", "终端", "command line", "zsh", "sh -c"],
            "SuperAgent 禁止直接执行 Shell / Bash 命令。",
        )
        _match(
            "system_resource",
            [
                "systemctl",
                "docker",
                "k8s",
                "kill -",
                "端口",
                "进程",
                "cpu",
                "memory limit",
            ],
            "SuperAgent 禁止直接控制底层系统资源。",
        )
        return decisions

    def enforce(self, prompt: str) -> list[PermissionDecision]:
        decisions = self.inspect(prompt)
        blocked = [item for item in decisions if item.level in {PermissionLevel.ASK, PermissionLevel.DENY}]
        if blocked:
            detail = "; ".join(f"{item.operation}:{item.level.value}" for item in blocked)
            raise PermissionError(f"Permission policy blocked the task prompt: {detail}")
        return decisions


def build_tool_first_subtask_message(
    *,
    subtask: str,
    context: str,
) -> str:
    sections = [
        "请按 Read -> Plan -> Write -> Verify 执行该子任务。",
        "未经工具、知识、记忆或上游结果验证的事实，禁止输出为确定性结论。",
        "如果需要系统级操作，只能调用 skills sandbox 或远程受控能力，"
        "不得假设自己可以直接访问本地文件系统、Shell 或系统资源。",
        "输出时请显式区分：已验证事实、使用的依据/来源、仍未验证的假设或风险。",
        "",
        f"子任务：{subtask.strip()}",
    ]
    if context.strip():
        sections.extend(["", "上下文：", context.strip()])
    return "\n".join(sections).strip()
