from __future__ import annotations

import os

RUNTIME_MODE_PLANNER_EXECUTOR = "planner_executor"
RUNTIME_MODE_ORCHESTRATOR = "orchestrator"
SUPPORTED_RUNTIME_MODES = {
    RUNTIME_MODE_PLANNER_EXECUTOR,
    RUNTIME_MODE_ORCHESTRATOR,
}


def load_runtime_mode() -> str:
    value = (os.getenv("SUPERVISOR_RUNTIME_MODE") or "").strip().lower()
    if not value:
        return RUNTIME_MODE_PLANNER_EXECUTOR
    if value not in SUPPORTED_RUNTIME_MODES:
        return RUNTIME_MODE_PLANNER_EXECUTOR
    return value


def is_orchestrator_mode(mode: str) -> bool:
    return mode == RUNTIME_MODE_ORCHESTRATOR
