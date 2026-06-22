from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable


def _safe_scope(value: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    return normalized.strip("_") or "unknown"


@dataclass(frozen=True)
class MemoryScopeSettings:
    enabled: bool = True
    mode: str = "per_account_index"
    index_template: str = "{base_index}__acct_{account_id}"


class TenantScopedLongTermMemoryFactory:
    def __init__(
        self,
        *,
        app_name: str,
        backend: str,
        base_index: str,
        backend_config: dict[str, Any],
        settings: MemoryScopeSettings,
        memory_cls: Callable[..., Any],
    ) -> None:
        self.app_name = app_name
        self.backend = backend
        self.base_index = base_index
        self.backend_config = dict(backend_config)
        self.settings = settings
        self.memory_cls = memory_cls
        self._cache: dict[str, Any] = {}

    def get(self, account_id: str = ""):
        if not self.settings.enabled or self.settings.mode == "shared":
            cache_key = "__shared__"
            index = self.base_index
        else:
            safe_account_id = _safe_scope(account_id)
            cache_key = safe_account_id
            index = self.settings.index_template.format(
                base_index=self.base_index,
                account_id=safe_account_id,
                app_name=_safe_scope(self.app_name),
            )

        if cache_key not in self._cache:
            self._cache[cache_key] = self._build_memory(index)
        return self._cache[cache_key]

    def _build_memory(self, index: str):
        if self.backend_config:
            backend_config = dict(self.backend_config)
            backend_config["index"] = index
            return self.memory_cls(
                backend=self.backend,
                app_name=self.app_name,
                backend_config=backend_config,
            )
        return self.memory_cls(
            backend=self.backend,
            app_name=self.app_name,
            index=index,
        )
