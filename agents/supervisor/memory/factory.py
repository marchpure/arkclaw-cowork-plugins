from __future__ import annotations

import os

from memory.short_term_memory import ShortTermMemory


def _env_first(*names: str, default: str = "") -> str:
    for name in names:
        value = os.getenv(name)
        if value is not None and value.strip():
            return value.strip()
    return default


def build_short_term_memory() -> ShortTermMemory:
    backend = _env_first(
        "SUPERVISOR_SHORT_TERM_MEMORY_BACKEND",
        "SHORT_TERM_MEMORY_BACKEND",
        default="postgresql",
    )

    if backend == "api":
        timeout = float(
            _env_first(
                "SUPERVISOR_SESSION_SERVER_TIMEOUT",
                "SESSION_SERVER_TIMEOUT",
                default="30",
            )
        )
        return ShortTermMemory(
            backend="api",
            backend_configs={
                "base_url": _env_first(
                    "SUPERVISOR_SESSION_SERVER_URL",
                    "SESSION_SERVER_URL",
                ),
                "api_key": _env_first(
                    "SUPERVISOR_SESSION_SERVER_API_KEY",
                    "SESSION_SERVER_API_KEY",
                ),
                "timeout": timeout,
            },
        )

    return ShortTermMemory(backend=backend)
