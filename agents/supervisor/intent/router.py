from __future__ import annotations

from typing import Callable

from capability_registry import CapabilityType

from intent.grounding import IntentGrounder
from intent.schemas import (
    GroundedIntent,
    IntentCapabilityCandidate,
    IntentDecision,
    IntentType,
    RiskLevel,
)
from intent.tenant_context import TenantIntentContext, TenantIntentContextLoader

# Callable that returns the user's uploaded filenames (any session) given
# (account_id, user_id). Optional — when set the router can recognise a
# prompt like "解读下 supplier_contract.pdf" as a file_qa intent even
# though no keyword from the FILE_QA keyword list is present.
FileNameProvider = Callable[[str, str], list[str]]


class TenantIntentRouter:
    def __init__(
        self,
        context_loader: TenantIntentContextLoader,
        *,
        grounder: IntentGrounder | None = None,
        file_name_provider: FileNameProvider | None = None,
    ) -> None:
        self.context_loader = context_loader
        self.grounder = grounder or IntentGrounder()
        self.file_name_provider = file_name_provider

    def route(
        self,
        *,
        prompt: str,
        account_id: str = "",
        user_id: str = "",
    ) -> GroundedIntent:
        context = self.context_loader.load(account_id=account_id, user_id=user_id)
        decision = self.classify_with_policy(
            prompt=prompt,
            context=context,
            account_id=account_id,
            user_id=user_id,
        )
        return self.grounder.ground(decision, context)

    def classify_with_policy(
        self,
        *,
        prompt: str,
        context: TenantIntentContext,
        account_id: str = "",
        user_id: str = "",
    ) -> IntentDecision:
        text = prompt.strip()
        lowered = text.lower()
        if not text:
            return IntentDecision(
                intent_type=IntentType.CLARIFICATION,
                confidence=1.0,
                missing_slots=["用户请求"],
                reasoning_summary="用户请求为空，需要先澄清。",
            )

        # File-name detection runs BEFORE the keyword/glossary checks
        # because filename references are the strongest signal we have
        # that the user wants file_qa. Keyword matching (`文件 / 文档`)
        # is a fallback for prompts that mention the topic but not a
        # specific file name.
        if self._prompt_mentions_known_file(lowered, account_id=account_id, user_id=user_id):
            return self._decision(
                intent_type=IntentType.FILE_QA,
                capability_type=CapabilityType.FILE_QA.value,
                capability_name="file_qa",
                confidence=0.9,
                reason="用户在提问中提到了已上传文件的名称，按文件问答处理。",
            )

        risk_keywords = context.routing_policy.get("high_risk_keywords") or [
            "删除",
            "清空",
            "支付",
            "转账",
            "kill",
            "rm -",
            "drop table",
        ]
        if any(str(item).lower() in lowered for item in risk_keywords):
            return IntentDecision(
                intent_type=IntentType.PLAN,
                confidence=0.8,
                risk_level=RiskLevel.HIGH,
                reasoning_summary="命中高风险操作关键词，需要确认。",
            )

        glossary_decision = self._match_glossary(text=text, context=context)
        if glossary_decision is not None:
            return glossary_decision

        checks = [
            (
                IntentType.PLAN,
                CapabilityType.SKILLS_SANDBOX.value,
                self._first_capability_name(
                    context=context,
                    capability_type=CapabilityType.SKILLS_SANDBOX.value,
                    fallback="code_sandbox",
                ),
                ["sandbox", "沙箱", "运行脚本", "执行代码", "跑代码", "生成文件", "处理文件"],
                "用户需要把可能越界的代码或文件处理任务提交到 Skills Sandbox。",
            ),
            (
                IntentType.PERSONAL_TASK,
                CapabilityType.PERSONAL_TASK.value,
                "personal_task",
                ["提醒", "待办", "日程", "明天叫我", "定时", "任务"],
                "用户希望创建或管理个人任务。",
            ),
            (
                IntentType.FILE_QA,
                CapabilityType.FILE_QA.value,
                "file_qa",
                ["文件", "文档", "pdf", "docx", "ppt", "表格", "附件", "上传"],
                "用户围绕文件内容提问。",
            ),
            (
                IntentType.MULTIMODAL,
                CapabilityType.MULTIMODAL.value,
                "multimodal",
                ["图片", "截图", "ocr", "图表", "视频", "音频", "照片"],
                "用户需要多模态内容解析。",
            ),
            (
                IntentType.ENTERPRISE_KNOWLEDGE,
                CapabilityType.ENTERPRISE_KNOWLEDGE.value,
                "enterprise_knowledge",
                ["公司", "内部", "制度", "流程", "规范", "知识库", "产品资料"],
                "用户需要查询企业私域知识。",
            ),
            (
                IntentType.SEARCH,
                CapabilityType.AI_SEARCH.value,
                "ai_search",
                ["搜索", "查一下", "最新", "今天", "新闻", "价格", "行情"],
                "用户需要开放域或时效性搜索。",
            ),
        ]
        for intent_type, capability_type, capability_name, keywords, reason in checks:
            if any(keyword in lowered or keyword in text for keyword in keywords):
                return self._decision(
                    intent_type=intent_type,
                    capability_type=capability_type,
                    capability_name=capability_name,
                    confidence=0.86,
                    reason=reason,
                )

        a2a_match = self._match_a2a_capability(text=text, context=context)
        if a2a_match is not None:
            return a2a_match

        return IntentDecision(
            intent_type=IntentType.DIRECT_ANSWER,
            confidence=0.65,
            reasoning_summary="未命中外部能力路由规则，优先直接回答。",
        )

    def _prompt_mentions_known_file(
        self,
        lowered_text: str,
        *,
        account_id: str,
        user_id: str,
    ) -> bool:
        """Return True if the prompt mentions any file the user has
        uploaded (full name or stem).

        Without the file-name provider this short-circuits to False, so
        existing tests (which don't wire the provider) behave exactly
        as before.
        """
        if self.file_name_provider is None:
            return False
        try:
            names = self.file_name_provider(account_id, user_id)
        except Exception:
            return False
        if not names:
            return False
        for raw_name in names:
            name = (raw_name or "").strip()
            if not name:
                continue
            lower_name = name.lower()
            if lower_name in lowered_text:
                return True
            if "." in lower_name:
                stem = lower_name.rsplit(".", 1)[0].strip()
                # Require at least 3 chars to avoid trivially short
                # stems matching at random ("a.pdf" → stem "a" matches
                # anything containing the letter a).
                if stem and len(stem) >= 3 and stem in lowered_text:
                    return True
        return False

    def _first_capability_name(
        self,
        *,
        context: TenantIntentContext,
        capability_type: str,
        fallback: str,
    ) -> str:
        for capability in context.capabilities:
            if capability.type_value == capability_type:
                return capability.name
        return fallback

    def _match_glossary(
        self,
        *,
        text: str,
        context: TenantIntentContext,
    ) -> IntentDecision | None:
        for term, capability_name in context.business_glossary.items():
            if term not in text:
                continue
            capability = next(
                (item for item in context.capabilities if item.name == capability_name),
                None,
            )
            capability_type = capability.type_value if capability is not None else ""
            return self._decision(
                intent_type=IntentType.PLAN,
                capability_type=capability_type,
                capability_name=capability_name,
                confidence=0.9,
                reason=f"命中租户业务词典: {term} => {capability_name}",
                tenant_terms=[term],
            )
        return None

    def _match_a2a_capability(
        self,
        *,
        text: str,
        context: TenantIntentContext,
    ) -> IntentDecision | None:
        lowered = text.lower()
        for capability in context.capabilities:
            if capability.type_value != CapabilityType.A2A.value:
                continue
            haystack = f"{capability.name} {capability.description}".lower()
            terms = [item for item in capability.name.lower().split("_") if item]
            if capability.name in text or any(term and term in lowered for term in terms):
                return self._decision(
                    intent_type=IntentType.PLAN,
                    capability_type=CapabilityType.A2A.value,
                    capability_name=capability.name,
                    confidence=0.82,
                    reason=f"用户请求匹配 A2A 能力: {haystack[:120]}",
                )
        return None

    def _decision(
        self,
        *,
        intent_type: IntentType,
        capability_type: str,
        capability_name: str,
        confidence: float,
        reason: str,
        tenant_terms: list[str] | None = None,
    ) -> IntentDecision:
        return IntentDecision(
            intent_type=intent_type,
            confidence=confidence,
            capability_candidates=[
                IntentCapabilityCandidate(
                    name=capability_name,
                    type=capability_type,
                    reason=reason,
                )
            ],
            tenant_terms=list(tenant_terms or []),
            reasoning_summary=reason,
        )
