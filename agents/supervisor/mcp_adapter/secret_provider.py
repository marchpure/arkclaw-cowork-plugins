from __future__ import annotations

import os
from typing import Protocol


class SecretProvider(Protocol):
    def resolve(self, ref: str) -> str: ...


class EnvSecretProvider:
    """Resolve `env://NAME` or bare `NAME` references from environment."""

    def resolve(self, ref: str) -> str:
        if not ref:
            return ""
        if ref.startswith("env://"):
            name = ref[len("env://") :]
        else:
            name = ref
        value = os.getenv(name)
        if value is None:
            raise KeyError(f"env secret {name!r} not set")
        return value


class InMemorySecretProvider:
    """Test-friendly provider backed by a dict."""

    def __init__(self, store: dict[str, str] | None = None) -> None:
        self._store: dict[str, str] = dict(store or {})

    def put(self, ref: str, value: str) -> None:
        self._store[ref] = value

    def resolve(self, ref: str) -> str:
        if not ref:
            return ""
        if ref not in self._store:
            raise KeyError(f"secret {ref!r} not found")
        return self._store[ref]
