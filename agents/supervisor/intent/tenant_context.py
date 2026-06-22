from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

from capability_registry import CapabilityDescriptor, CapabilityRegistry


def _env_json(name: str) -> dict[str, Any]:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError(f"{name} must be a JSON object.")
    return parsed


@dataclass(frozen=True)
class TenantIntentContext:
    account_id: str = ""
    user_id: str = ""
    capabilities: list[CapabilityDescriptor] = field(default_factory=list)
    enabled_capability_names: set[str] = field(default_factory=set)
    business_glossary: dict[str, str] = field(default_factory=dict)
    routing_policy: dict[str, Any] = field(default_factory=dict)
    default_knowledge_scope: str = ""
    permission_profile: dict[str, Any] = field(default_factory=dict)
    examples: list[dict[str, Any]] = field(default_factory=list)

    def capability_names(self) -> set[str]:
        return {capability.name for capability in self.capabilities}

    def describe_for_prompt(self) -> str:
        capability_lines = [
            f" - {item.name} [{item.type_value}]：{item.description or '无描述'}" for item in self.capabilities
        ]
        glossary_lines = [f" - {term} => {target}" for term, target in sorted(self.business_glossary.items())]
        policy_lines = [f" - {key}: {value}" for key, value in sorted(self.routing_policy.items())]
        return "\n".join(
            [
                "[租户可用能力]",
                "\n".join(capability_lines) or " - 无",
                "",
                "[租户业务词典]",
                "\n".join(glossary_lines) or " - 无",
                "",
                "[租户路由策略]",
                "\n".join(policy_lines) or " - 无",
            ]
        ).strip()


class TenantIntentContextLoader:
    def __init__(
        self,
        capability_registry: CapabilityRegistry,
        *,
        config: dict[str, Any] | None = None,
    ) -> None:
        self.capability_registry = capability_registry
        self.config = config if config is not None else _env_json("SUPERVISOR_TENANT_INTENT_CONFIG")

    def load(self, account_id: str = "", user_id: str = "") -> TenantIntentContext:
        default_config = self._section("default")
        account_config = self._account_section(account_id)
        merged = self._merge_config(default_config, account_config)
        enabled_names = self._enabled_capability_names(merged)
        capabilities = [
            capability
            for capability in self.capability_registry.list()
            if not enabled_names or capability.name in enabled_names
        ]
        return TenantIntentContext(
            account_id=account_id,
            user_id=user_id,
            capabilities=capabilities,
            enabled_capability_names={item.name for item in capabilities},
            business_glossary=dict(merged.get("business_glossary") or {}),
            routing_policy=dict(merged.get("routing_policy") or {}),
            default_knowledge_scope=str(merged.get("default_knowledge_scope") or ""),
            permission_profile=dict(merged.get("permission_profile") or {}),
            examples=list(merged.get("examples") or []),
        )

    def _section(self, name: str) -> dict[str, Any]:
        value = self.config.get(name) if isinstance(self.config, dict) else None
        return dict(value) if isinstance(value, dict) else {}

    def _account_section(self, account_id: str) -> dict[str, Any]:
        accounts = self.config.get("accounts") if isinstance(self.config, dict) else None
        if not isinstance(accounts, dict):
            return {}
        value = accounts.get(account_id)
        return dict(value) if isinstance(value, dict) else {}

    def _enabled_capability_names(self, config: dict[str, Any]) -> set[str]:
        raw = config.get("enabled_capabilities")
        if not raw:
            return set()
        if not isinstance(raw, list):
            raise ValueError("enabled_capabilities must be a list.")
        return {str(item).strip() for item in raw if str(item).strip()}

    def _merge_config(self, default: dict[str, Any], account: dict[str, Any]) -> dict[str, Any]:
        merged = dict(default)
        for key, value in account.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                nested = dict(merged[key])
                nested.update(value)
                merged[key] = nested
            else:
                merged[key] = value
        return merged
