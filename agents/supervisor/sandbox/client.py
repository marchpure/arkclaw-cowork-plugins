from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable, Protocol

from .errors import SandboxSubmitError
from .models import (
    SandboxArtifact,
    SandboxJobHandle,
    SandboxJobSpec,
    SandboxJobState,
    SandboxJobStatus,
)


class SandboxClient(Protocol):
    async def submit(self, spec: SandboxJobSpec) -> SandboxJobHandle: ...

    async def poll(self, handle: SandboxJobHandle) -> SandboxJobStatus: ...

    async def fetch_artifacts(self, handle: SandboxJobHandle) -> list[SandboxArtifact]: ...

    async def cancel(self, handle: SandboxJobHandle, *, reason: str = "") -> None: ...

    async def aclose(self) -> None: ...


SkillHandler = Callable[
    [SandboxJobSpec],
    Awaitable[tuple[int, str, list[SandboxArtifact]]],
]


@dataclass
class _InMemoryJob:
    handle: SandboxJobHandle
    status: SandboxJobStatus
    task: asyncio.Task | None = None
    cancelled: bool = False
    cancel_reason: str = ""


@dataclass
class InMemorySandboxClient:
    handlers: dict[str, SkillHandler] = field(default_factory=dict)
    backend_name: str = "in_memory"
    _jobs: dict[str, _InMemoryJob] = field(default_factory=dict)

    def register(self, skill_id: str, handler: SkillHandler) -> None:
        self.handlers[skill_id] = handler

    async def submit(self, spec: SandboxJobSpec) -> SandboxJobHandle:
        handler = self.handlers.get(spec.skill_id)
        if handler is None:
            raise SandboxSubmitError(
                f"no handler for skill {spec.skill_id!r}",
                details={"skill_id": spec.skill_id},
            )
        job_id = uuid.uuid4().hex
        handle = SandboxJobHandle(
            job_id=job_id,
            backend=self.backend_name,
            submitted_at=datetime.now(timezone.utc),
            spec=spec,
        )
        status = SandboxJobStatus(
            job_id=job_id,
            state=SandboxJobState.QUEUED,
        )
        record = _InMemoryJob(handle=handle, status=status)
        self._jobs[job_id] = record
        record.task = asyncio.create_task(self._run(record, handler))
        return handle

    async def _run(self, record: _InMemoryJob, handler: SkillHandler) -> None:
        record.status = SandboxJobStatus(
            job_id=record.handle.job_id,
            state=SandboxJobState.RUNNING,
            started_at=datetime.now(timezone.utc),
        )
        try:
            exit_code, message, artifacts = await handler(record.handle.spec)
            if record.cancelled:
                return
            terminal = SandboxJobState.COMPLETED if exit_code == 0 else SandboxJobState.FAILED
            record.status = SandboxJobStatus(
                job_id=record.handle.job_id,
                state=terminal,
                started_at=record.status.started_at,
                completed_at=datetime.now(timezone.utc),
                exit_code=exit_code,
                message=message,
                artifacts=tuple(artifacts),
            )
        except asyncio.CancelledError:
            record.status = SandboxJobStatus(
                job_id=record.handle.job_id,
                state=SandboxJobState.CANCELLED,
                started_at=record.status.started_at,
                completed_at=datetime.now(timezone.utc),
                message=record.cancel_reason or "cancelled",
            )
            raise
        except Exception as exc:
            record.status = SandboxJobStatus(
                job_id=record.handle.job_id,
                state=SandboxJobState.FAILED,
                started_at=record.status.started_at,
                completed_at=datetime.now(timezone.utc),
                exit_code=-1,
                message=str(exc),
            )

    async def poll(self, handle: SandboxJobHandle) -> SandboxJobStatus:
        record = self._jobs.get(handle.job_id)
        if record is None:
            raise SandboxSubmitError(f"unknown job {handle.job_id!r}", details={"job_id": handle.job_id})
        return record.status

    async def fetch_artifacts(self, handle: SandboxJobHandle) -> list[SandboxArtifact]:
        status = await self.poll(handle)
        return list(status.artifacts)

    async def cancel(self, handle: SandboxJobHandle, *, reason: str = "") -> None:
        record = self._jobs.get(handle.job_id)
        if record is None:
            return
        record.cancelled = True
        record.cancel_reason = reason
        if record.task is not None and not record.task.done():
            record.task.cancel()
        record.status = SandboxJobStatus(
            job_id=record.handle.job_id,
            state=SandboxJobState.CANCELLED,
            started_at=record.status.started_at,
            completed_at=datetime.now(timezone.utc),
            message=reason or "cancelled",
        )

    async def aclose(self) -> None:
        for record in list(self._jobs.values()):
            if record.task is not None and not record.task.done():
                record.task.cancel()
        self._jobs.clear()
