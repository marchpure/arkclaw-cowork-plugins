from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class IntentType(str, Enum):
    DIRECT_ANSWER = "direct_answer"
    PLAN = "plan"
    SEARCH = "search"
    ENTERPRISE_KNOWLEDGE = "enterprise_knowledge"
    FILE_QA = "file_qa"
    MULTIMODAL = "multimodal"
    PERSONAL_TASK = "personal_task"
    CLARIFICATION = "clarification"
    UNSUPPORTED = "unsupported"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class IntentCapabilityCandidate(BaseModel):
    name: str
    type: str
    reason: str = ""


class IntentDecision(BaseModel):
    intent_type: IntentType = IntentType.DIRECT_ANSWER
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    capability_candidates: list[IntentCapabilityCandidate] = Field(default_factory=list)
    missing_slots: list[str] = Field(default_factory=list)
    risk_level: RiskLevel = RiskLevel.LOW
    tenant_terms: list[str] = Field(default_factory=list)
    reasoning_summary: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)

    def to_state(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class GroundingStatus(str, Enum):
    ALLOWED = "allowed"
    CLARIFY = "clarify"
    UNSUPPORTED = "unsupported"
    NEED_CONFIRMATION = "need_confirmation"


class GroundedIntent(BaseModel):
    status: GroundingStatus
    decision: IntentDecision
    allowed_capabilities: list[IntentCapabilityCandidate] = Field(default_factory=list)
    blocked_reasons: list[str] = Field(default_factory=list)
    guidance: str = ""

    def to_state(self) -> dict[str, Any]:
        return self.model_dump(mode="json")
