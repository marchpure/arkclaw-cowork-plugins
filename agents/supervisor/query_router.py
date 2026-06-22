from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import BaseModel, Field

from text_utils import normalize_text

QUERY_INTENT_EXACT_LOOKUP = "exact_lookup"
QUERY_INTENT_SEMANTIC_SEARCH = "semantic_search"
QUERY_STRATEGY_KV_EXACT_LOOKUP = "kv_exact_lookup"
QUERY_STRATEGY_VECTOR_SEMANTIC_SEARCH = "vector_semantic_search"
QUERY_INTENT_STATE_KEY = "queryIntent"
QUERY_ROUTED_PROMPT_STATE_KEY = "queryRoutedPrompt"


class QueryIntent(BaseModel):
    type: str = QUERY_INTENT_SEMANTIC_SEARCH
    retrieval_strategy: str = QUERY_STRATEGY_VECTOR_SEMANTIC_SEARCH
    verification_required: bool = True
    reason: str = ""
    signals: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class QueryIntentRouter:
    exact_lookup_threshold: int = 2

    def classify(self, prompt: str) -> QueryIntent:
        text = normalize_text(prompt)
        lowered = text.lower()
        exact_signals: list[str] = []
        semantic_signals: list[str] = []

        if re.search(r"[\"'“”‘’《》].{1,80}[\"'“”‘’《》]", text):
            exact_signals.append("quoted_term")
        if re.search(r"\b[a-z]+[-_][a-z0-9_-]+\b", lowered):
            exact_signals.append("slug_or_key")
        if re.search(r"\b[a-z]{2,}\d{2,}\b", lowered) or re.search(r"\b\d{4,}\b", lowered):
            exact_signals.append("id_or_code")
        if any(
            token in text
            for token in (
                "精确",
                "准确",
                "原文",
                "精确查询",
                "精确匹配",
                "全称",
                "编号",
                "ID",
                "id",
                "字段",
                "键名",
                "函数名",
                "类名",
                "文件名",
                "报错码",
                "版本号",
            )
        ):
            exact_signals.append("exact_lookup_language")

        if any(
            token in text
            for token in (
                "总结",
                "概括",
                "分析",
                "解释",
                "对比",
                "比较",
                "推荐",
                "相关",
                "类似",
                "语义",
                "背景",
                "原因",
                "趋势",
            )
        ):
            semantic_signals.append("semantic_language")
        if len(text) >= 40:
            semantic_signals.append("long_query")
        if any(token in text for token in ("怎么", "为什么", "如何", "哪些", "区别", "影响")):
            semantic_signals.append("open_question")

        if len(exact_signals) >= self.exact_lookup_threshold and len(exact_signals) >= len(semantic_signals):
            return QueryIntent(
                type=QUERY_INTENT_EXACT_LOOKUP,
                retrieval_strategy=QUERY_STRATEGY_KV_EXACT_LOOKUP,
                verification_required=True,
                reason="matched exact lookup signals",
                signals=exact_signals,
            )
        return QueryIntent(
            type=QUERY_INTENT_SEMANTIC_SEARCH,
            retrieval_strategy=QUERY_STRATEGY_VECTOR_SEMANTIC_SEARCH,
            verification_required=True,
            reason="default to semantic search for open-ended retrieval",
            signals=semantic_signals or ["default_semantic"],
        )


def build_routed_prompt(prompt: str, intent: QueryIntent) -> str:
    cleaned_prompt = normalize_text(prompt)
    return (
        "[QueryRouter]\n"
        "intent:\n"
        f"  type: {intent.type}\n"
        f"  retrieval_strategy: {intent.retrieval_strategy}\n"
        "  verification_required: "
        f"{str(intent.verification_required).lower()}\n"
        f"  reason: {intent.reason}\n"
        "  signals: "
        f"{', '.join(intent.signals) if intent.signals else 'none'}\n\n"
        "[RoutingRules]\n"
        "- 先做意图分类，再选择检索策略。\n"
        "- ID / 编号 / 键名 / 字段 / 函数名 / 类名 / 文件名 / 精确术语："
        "走 KV / 数据库精确查询。\n"
        "- 开放式问题 / 分析 / 总结 / 对比 / 解释 / 背景："
        "走 Vector 语义检索。\n"
        "- 严格遵循先路由、再检索、最后做校验；"
        "没有校验的内容不能作为确定结论。\n\n"
        "[OriginalUserRequest]\n"
        f"{cleaned_prompt}"
    ).strip()
