from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .errors import SandboxPermissionDenied
from .models import SandboxJobSpec


@dataclass(frozen=True)
class AccountSkillPolicy:
    allow_skills: frozenset[str] = field(default_factory=frozenset)
    destructive_skills: frozenset[str] = field(default_factory=frozenset)
    deny_skills: frozenset[str] = field(default_factory=frozenset)


@dataclass
class SandboxPolicy:
    defaults: AccountSkillPolicy = field(default_factory=AccountSkillPolicy)
    accounts: dict[str, AccountSkillPolicy] = field(default_factory=dict)
    user_overrides: dict[tuple[str, str], AccountSkillPolicy] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any] | None) -> "SandboxPolicy":
        payload = payload or {}
        defaults = _account_policy(payload.get("defaults"))
        accounts: dict[str, AccountSkillPolicy] = {}
        for account_id, value in (payload.get("accounts") or {}).items():
            accounts[str(account_id)] = _account_policy(value)
        user_overrides: dict[tuple[str, str], AccountSkillPolicy] = {}
        for entry in payload.get("user_overrides") or []:
            account_id = str(entry.get("account_id", ""))
            user_id = str(entry.get("user_id", ""))
            if not account_id or not user_id:
                continue
            user_overrides[(account_id, user_id)] = _account_policy(entry)
        return cls(defaults=defaults, accounts=accounts, user_overrides=user_overrides)

    def resolve(self, *, account_id: str, user_id: str) -> AccountSkillPolicy:
        override = self.user_overrides.get((account_id, user_id))
        if override is not None:
            return override
        return self.accounts.get(account_id, self.defaults)

    def authorize(self, spec: SandboxJobSpec) -> None:
        policy = self.resolve(account_id=spec.account_id, user_id=spec.user_id)
        if spec.skill_id in policy.deny_skills:
            raise SandboxPermissionDenied(
                f"skill {spec.skill_id!r} explicitly denied",
                details={"account_id": spec.account_id, "user_id": spec.user_id},
            )
        if spec.skill_id not in policy.allow_skills:
            raise SandboxPermissionDenied(
                f"skill {spec.skill_id!r} not enabled for this user",
                details={"account_id": spec.account_id, "user_id": spec.user_id},
            )

    def is_destructive(self, spec: SandboxJobSpec) -> bool:
        if spec.destructive:
            return True
        policy = self.resolve(account_id=spec.account_id, user_id=spec.user_id)
        return spec.skill_id in policy.destructive_skills


def _account_policy(value: Any) -> AccountSkillPolicy:
    if not isinstance(value, dict):
        return AccountSkillPolicy()
    return AccountSkillPolicy(
        allow_skills=frozenset(value.get("allow_skills") or []),
        destructive_skills=frozenset(value.get("destructive_skills") or []),
        deny_skills=frozenset(value.get("deny_skills") or []),
    )


ApprovalChecker = Callable[[SandboxJobSpec], Awaitable[bool]]
