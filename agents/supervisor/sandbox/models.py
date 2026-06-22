from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class SandboxJobState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"

    @property
    def is_terminal(self) -> bool:
        return self in {
            SandboxJobState.COMPLETED,
            SandboxJobState.FAILED,
            SandboxJobState.CANCELLED,
            SandboxJobState.TIMEOUT,
        }


@dataclass(frozen=True)
class SandboxResourceLimits:
    cpu: float | None = None
    memory_mb: int | None = None
    timeout_seconds: float = 600.0
    max_artifact_bytes: int = 64 * 1024 * 1024
    network_egress: tuple[str, ...] = ()


@dataclass(frozen=True)
class SandboxJobSpec:
    skill_id: str
    inputs: dict[str, Any]
    account_id: str
    user_id: str
    session_id: str
    task_id: str
    step_id: str
    trace_id: str
    idriver_workdir: str
    expected_artifacts: tuple[str, ...] = ()
    destructive: bool = False
    require_approval: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)
    resource_limits: SandboxResourceLimits = field(
        default_factory=SandboxResourceLimits,
    )


@dataclass(frozen=True)
class SandboxJobHandle:
    job_id: str
    backend: str
    submitted_at: datetime
    spec: SandboxJobSpec


@dataclass(frozen=True)
class SandboxArtifact:
    artifact_id: str
    kind: str
    name: str
    idriver_path: str
    size_bytes: int = 0
    sha256: str = ""
    mime_type: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SandboxJobStatus:
    job_id: str
    state: SandboxJobState
    progress: float = 0.0
    exit_code: int | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    message: str = ""
    artifacts: tuple[SandboxArtifact, ...] = ()
    logs_tail: tuple[str, ...] = ()
