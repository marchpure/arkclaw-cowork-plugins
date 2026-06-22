from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from capability_registry import CapabilityDescriptor, CapabilityRegistry, CapabilityType

from intent.router import TenantIntentRouter
from intent.tenant_context import TenantIntentContextLoader


@dataclass(frozen=True)
class IntentEvalCase:
    account_id: str
    query: str
    expected_intent_type: str
    expected_status: str = "allowed"
    expected_capability: str = ""
    user_id: str = "eval-user"
    notes: str = ""


@dataclass(frozen=True)
class IntentEvalResult:
    case: IntentEvalCase
    actual_status: str
    actual_intent_type: str
    actual_capabilities: list[str]
    passed: bool
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.case.account_id,
            "query": self.case.query,
            "expected_status": self.case.expected_status,
            "actual_status": self.actual_status,
            "expected_intent_type": self.case.expected_intent_type,
            "actual_intent_type": self.actual_intent_type,
            "expected_capability": self.case.expected_capability,
            "actual_capabilities": self.actual_capabilities,
            "passed": self.passed,
            "reason": self.reason,
            "notes": self.case.notes,
        }


def load_eval_cases(path: str | Path) -> list[IntentEvalCase]:
    cases: list[IntentEvalCase] = []
    for line_no, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        payload = json.loads(raw)
        try:
            cases.append(IntentEvalCase(**payload))
        except TypeError as exc:
            raise ValueError(f"invalid eval case at line {line_no}: {exc}") from exc
    return cases


def run_eval_cases(
    cases: Iterable[IntentEvalCase],
    *,
    registry: CapabilityRegistry | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run deterministic tenant intent evals against the real router.

    评测 runner 不绕过租户上下文和 grounding：每条样例都会用自己的
    account_id/user_id 加载能力 allowlist、业务词典和高风险策略。
    """

    loader = TenantIntentContextLoader(
        registry or build_eval_registry(),
        config=config or build_eval_tenant_config(),
    )
    router = TenantIntentRouter(loader)
    results: list[IntentEvalResult] = []
    for case in cases:
        grounded = router.route(
            prompt=case.query,
            account_id=case.account_id,
            user_id=case.user_id,
        )
        actual_status = grounded.status.value
        actual_intent = grounded.decision.intent_type.value
        actual_capabilities = [item.name for item in grounded.allowed_capabilities]
        passed, reason = _match_case(
            case=case,
            actual_status=actual_status,
            actual_intent=actual_intent,
            actual_capabilities=actual_capabilities,
        )
        results.append(
            IntentEvalResult(
                case=case,
                actual_status=actual_status,
                actual_intent_type=actual_intent,
                actual_capabilities=actual_capabilities,
                passed=passed,
                reason=reason,
            )
        )
    return {
        "total": len(results),
        "passed": sum(1 for item in results if item.passed),
        "failed": sum(1 for item in results if not item.passed),
        "results": [item.to_dict() for item in results],
    }


def build_eval_registry() -> CapabilityRegistry:
    return CapabilityRegistry(
        [
            CapabilityDescriptor(
                name="crm_mcp",
                type=CapabilityType.MCP,
                description="CRM customer and contract tools",
            ),
            CapabilityDescriptor(name="ai_search", type=CapabilityType.AI_SEARCH),
            CapabilityDescriptor(
                name="enterprise_knowledge",
                type=CapabilityType.ENTERPRISE_KNOWLEDGE,
            ),
            CapabilityDescriptor(name="file_qa", type=CapabilityType.FILE_QA),
            CapabilityDescriptor(name="multimodal", type=CapabilityType.MULTIMODAL),
            CapabilityDescriptor(name="personal_task", type=CapabilityType.PERSONAL_TASK),
            CapabilityDescriptor(
                name="code_sandbox",
                type=CapabilityType.SKILLS_SANDBOX,
                description="Run risky code and file operations inside sandbox",
            ),
        ]
    )


def build_eval_tenant_config() -> dict[str, Any]:
    enabled = [
        "crm_mcp",
        "ai_search",
        "enterprise_knowledge",
        "file_qa",
        "multimodal",
        "personal_task",
        "code_sandbox",
    ]
    return {
        "default": {
            "enabled_capabilities": enabled,
            "business_glossary": {
                "客户": "crm_mcp",
                "合同": "crm_mcp",
                "沙箱": "code_sandbox",
            },
            "routing_policy": {
                "high_risk_keywords": [
                    "删除",
                    "清空",
                    "支付",
                    "转账",
                    "kill",
                    "rm -",
                    "drop table",
                    "删库",
                ]
            },
        },
        "accounts": {
            "demo": {
                "enabled_capabilities": enabled,
            },
            "knowledge-only": {
                "enabled_capabilities": ["enterprise_knowledge", "ai_search"],
            },
        },
    }


def format_eval_summary(summary: dict[str, Any]) -> str:
    lines = [
        f"intent eval: {summary['passed']}/{summary['total']} passed",
    ]
    for item in summary["results"]:
        mark = "PASS" if item["passed"] else "FAIL"
        lines.append(
            f"{mark} account={item['account_id']} "
            f"expected={item['expected_status']}/{item['expected_intent_type']}/"
            f"{item['expected_capability'] or '-'} "
            f"actual={item['actual_status']}/{item['actual_intent_type']}/"
            f"{','.join(item['actual_capabilities']) or '-'} :: {item['query']}"
        )
        if item["reason"]:
            lines.append(f"  reason: {item['reason']}")
    return "\n".join(lines)


def _match_case(
    *,
    case: IntentEvalCase,
    actual_status: str,
    actual_intent: str,
    actual_capabilities: list[str],
) -> tuple[bool, str]:
    if actual_status != case.expected_status:
        return False, f"status mismatch: expected {case.expected_status}, got {actual_status}"
    if actual_intent != case.expected_intent_type:
        return False, f"intent mismatch: expected {case.expected_intent_type}, got {actual_intent}"
    if case.expected_capability and case.expected_capability not in actual_capabilities:
        return (
            False,
            "capability mismatch: expected " f"{case.expected_capability}, got {actual_capabilities}",
        )
    return True, ""


__all__ = [
    "IntentEvalCase",
    "IntentEvalResult",
    "build_eval_registry",
    "build_eval_tenant_config",
    "format_eval_summary",
    "load_eval_cases",
    "run_eval_cases",
]
