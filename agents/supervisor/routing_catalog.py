from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from query_router import (
    QUERY_INTENT_EXACT_LOOKUP,
    QUERY_INTENT_SEMANTIC_SEARCH,
    QueryIntent,
)


@dataclass(frozen=True)
class ToolRoutingProfile:
    name: str
    summary: str
    when_to_use: str
    exact_lookup_fit: bool = False
    semantic_search_fit: bool = False


@dataclass(frozen=True)
class AgentRoutingProfile:
    name: str
    summary: str
    when_to_use: str
    exact_lookup_fit: bool = False
    semantic_search_fit: bool = False


def build_progressive_memory_retrieval_policy() -> str:
    return (
        "[记忆/知识渐进式检索规则]\n"
        "1. 严格遵循先索引、再上下文、最后详情的渐进式披露，"
        "不得一上来拉取全量长文记忆。\n"
        "2. 第一层索引层：先返回紧凑索引，只保留 observation_id / 时间 / "
        "对象 / "
        "简短摘要，用于快速筛选。\n"
        "3. 第二层上下文层：只针对已筛出的少量核心 ID 展开时间线、"
        "关联上下文和会话背景。\n"
        "4. 第三层详情层：只对最终确认的 1-2 个核心 ID 拉取全量细节，"
        "并在最终回答前完成校验。\n"
        "5. exact_lookup 查询优先走 ID / KV / 数据库精确查询；"
        "semantic_search 查询优先走 Vector 语义检索。\n"
        "6. 先路由、再检索、最后做校验；"
        "无校验的记忆或知识不能直接当作最终事实输出。"
    )


def build_builtin_tool_profiles() -> list[ToolRoutingProfile]:
    return [
        ToolRoutingProfile(
            name="web_search",
            summary="公网/外部信息检索工具，适合查最新网页、公开资料和跨站事实。",
            when_to_use="当任务需要公开互联网信息、外部网页事实或开放域补充检索时使用；先搜索引，再收窄到少量高价值结果。",
            exact_lookup_fit=True,
            semantic_search_fit=True,
        ),
        ToolRoutingProfile(
            name="run_code",
            summary="确定性代码执行工具，适合计算、解析、验证、格式转换和批量处理。",
            when_to_use="当需要用代码做精确计算、规则验证、结构化提取、批量对比或结果复核时使用。",
            exact_lookup_fit=True,
            semantic_search_fit=False,
        ),
        ToolRoutingProfile(
            name="execute_skills",
            summary=("受控 sandbox 工具，适合文件、Shell、系统资源和跨沙箱技能执行。"),
            when_to_use=(
                "当任务涉及文件系统、命令执行、远程技能、"
                "iDriver 产物落盘或系统级动作时使用，"
                "禁止在 SuperAgent 本体直接做。"
            ),
            exact_lookup_fit=False,
            semantic_search_fit=False,
        ),
    ]


def build_agent_routing_profiles(
    sub_agents: Iterable[object],
) -> list[AgentRoutingProfile]:
    profiles: list[AgentRoutingProfile] = []
    for agent in sub_agents:
        name = str(getattr(agent, "agent_name", "")).strip()
        description = str(getattr(agent, "description", "")).strip()
        lowered = description.lower()
        exact_fit = any(
            token in lowered
            for token in (
                "lookup",
                "query",
                "search",
                "检索",
                "查询",
                "数据库",
                "知识库",
            )
        )
        semantic_fit = any(
            token in lowered
            for token in (
                "summary",
                "analysis",
                "research",
                "总结",
                "分析",
                "归纳",
                "推理",
            )
        )
        if not exact_fit and not semantic_fit:
            exact_fit = True
            semantic_fit = True
        profiles.append(
            AgentRoutingProfile(
                name=name,
                summary=description or "可执行远程子任务的通用 agent。",
                when_to_use=(
                    "适合精确查询和结构化执行。"
                    if exact_fit and not semantic_fit
                    else "适合语义分析、归纳总结和开放式处理。"
                    if semantic_fit and not exact_fit
                    else "适合通用执行，根据任务边界和输出要求调度。"
                ),
                exact_lookup_fit=exact_fit,
                semantic_search_fit=semantic_fit,
            )
        )
    profiles.append(
        AgentRoutingProfile(
            name="summary_agent",
            summary="本地汇总节点，负责聚合多个上游步骤结果并生成最终答案。",
            when_to_use="仅在多个上游结果需要统一整合、校验和面向用户输出时使用，不承担原始检索职责。",
            exact_lookup_fit=False,
            semantic_search_fit=True,
        )
    )
    return profiles


def format_tool_profiles(profiles: Iterable[ToolRoutingProfile]) -> str:
    lines: list[str] = []
    for profile in profiles:
        intent_fit: list[str] = []
        if profile.exact_lookup_fit:
            intent_fit.append(QUERY_INTENT_EXACT_LOOKUP)
        if profile.semantic_search_fit:
            intent_fit.append(QUERY_INTENT_SEMANTIC_SEARCH)
        lines.append(
            f"- {profile.name}：{profile.summary} "
            f"适用意图={','.join(intent_fit) or 'execution_only'}；"
            f"{profile.when_to_use}"
        )
    return "\n".join(lines)


def format_agent_profiles(profiles: Iterable[AgentRoutingProfile]) -> str:
    lines: list[str] = []
    for profile in profiles:
        intent_fit: list[str] = []
        if profile.exact_lookup_fit:
            intent_fit.append(QUERY_INTENT_EXACT_LOOKUP)
        if profile.semantic_search_fit:
            intent_fit.append(QUERY_INTENT_SEMANTIC_SEARCH)
        lines.append(
            f"- {profile.name}：{profile.summary} "
            f"适用意图={','.join(intent_fit) or 'finalization_only'}；"
            f"{profile.when_to_use}"
        )
    return "\n".join(lines)


def select_recommended_tools(intent: QueryIntent) -> list[str]:
    recommendations: list[str] = []
    if intent.type == QUERY_INTENT_EXACT_LOOKUP:
        recommendations.extend(["run_code", "web_search"])
    else:
        recommendations.extend(["web_search", "run_code"])
    recommendations.append("execute_skills")
    return recommendations


def select_recommended_agents(intent: QueryIntent, sub_agents: Iterable[object]) -> list[str]:
    profiles = build_agent_routing_profiles(sub_agents)
    selected = [
        profile.name
        for profile in profiles
        if (intent.type == QUERY_INTENT_EXACT_LOOKUP and profile.exact_lookup_fit)
        or (intent.type == QUERY_INTENT_SEMANTIC_SEARCH and profile.semantic_search_fit)
    ]
    return selected[:6]
