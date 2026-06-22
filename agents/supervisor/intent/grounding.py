from __future__ import annotations

from intent.schemas import (
    GroundedIntent,
    GroundingStatus,
    IntentCapabilityCandidate,
    IntentDecision,
    IntentType,
    RiskLevel,
)
from intent.tenant_context import TenantIntentContext


class IntentGrounder:
    def __init__(
        self,
        *,
        plan_threshold: float = 0.75,
        clarify_threshold: float = 0.45,
    ) -> None:
        self.plan_threshold = plan_threshold
        self.clarify_threshold = clarify_threshold

    def ground(
        self,
        decision: IntentDecision,
        context: TenantIntentContext,
    ) -> GroundedIntent:
        if decision.risk_level == RiskLevel.HIGH:
            return GroundedIntent(
                status=GroundingStatus.NEED_CONFIRMATION,
                decision=decision,
                blocked_reasons=["高风险意图需要用户确认后才能执行。"],
                guidance="请先向用户确认执行范围、影响和授权。",
            )

        if decision.intent_type in {IntentType.DIRECT_ANSWER, IntentType.CLARIFICATION}:
            return GroundedIntent(
                status=GroundingStatus.ALLOWED
                if decision.intent_type == IntentType.DIRECT_ANSWER
                else GroundingStatus.CLARIFY,
                decision=decision,
            )

        allowed, blocked = self._ground_capabilities(decision, context)
        if blocked:
            return GroundedIntent(
                status=GroundingStatus.UNSUPPORTED,
                decision=decision,
                allowed_capabilities=allowed,
                blocked_reasons=blocked,
                guidance="只允许调用当前租户已启用且真实存在的能力。",
            )

        if decision.missing_slots or decision.confidence < self.clarify_threshold:
            return GroundedIntent(
                status=GroundingStatus.CLARIFY,
                decision=decision,
                allowed_capabilities=allowed,
                guidance="意图缺少必要信息或置信度过低，应先追问澄清。",
            )

        if decision.confidence < self.plan_threshold:
            return GroundedIntent(
                status=GroundingStatus.CLARIFY,
                decision=decision,
                allowed_capabilities=allowed,
                guidance="候选能力存在，但置信度不足，建议让用户确认目标或范围。",
            )

        return GroundedIntent(
            status=GroundingStatus.ALLOWED,
            decision=decision,
            allowed_capabilities=allowed,
        )

    def _ground_capabilities(
        self,
        decision: IntentDecision,
        context: TenantIntentContext,
    ) -> tuple[list[IntentCapabilityCandidate], list[str]]:
        available = {capability.name: capability for capability in context.capabilities}
        allowed: list[IntentCapabilityCandidate] = []
        blocked: list[str] = []
        for candidate in decision.capability_candidates:
            capability = available.get(candidate.name)
            if capability is None:
                blocked.append(f"能力未启用或不存在: {candidate.name}")
                continue
            if candidate.type and candidate.type != capability.type_value:
                blocked.append(
                    f"能力类型不匹配: {candidate.name} expected={capability.type_value} actual={candidate.type}"
                )
                continue
            allowed.append(candidate)
        return allowed, blocked
