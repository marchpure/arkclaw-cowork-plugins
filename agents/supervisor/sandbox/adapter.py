from __future__ import annotations

import asyncio
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable

from adapter_contract import (
    AdapterContractError,
    ArtifactRef,
    SourceRef,
    build_adapter_error_result,
    build_adapter_result,
    require_adapter_context,
)

from .client import SandboxClient
from .errors import (
    SandboxArtifactMissing,
    SandboxError,
    SandboxJobFailed,
    SandboxPermissionDenied,
    SandboxSubmitError,
    SandboxTimeout,
)
from .models import (
    SandboxArtifact,
    SandboxJobHandle,
    SandboxJobSpec,
    SandboxJobState,
    SandboxJobStatus,
)
from .policy import ApprovalChecker, SandboxPolicy

AuditSink = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True)
class SandboxAdapterRequest:
    spec: SandboxJobSpec


@dataclass
class SandboxAdapter:
    client: SandboxClient
    policy: SandboxPolicy = field(default_factory=SandboxPolicy)
    approval_checker: ApprovalChecker | None = None
    audit_sink: AuditSink | None = None
    poll_min_seconds: float = 0.05
    poll_max_seconds: float = 1.0
    clock: Callable[[], float] = field(default=time.monotonic)

    async def execute(self, request: SandboxAdapterRequest) -> dict[str, Any]:
        spec = request.spec
        try:
            require_adapter_context(spec, adapter_name="sandbox")
        except AdapterContractError as exc:
            return build_adapter_error_result(
                message=str(exc),
                error_class="AdapterContractError",
                error_code="adapter_context_invalid",
            )
        started = self.clock()
        try:
            self.policy.authorize(spec)
            if self.policy.is_destructive(spec):
                await self._require_approval(spec)
            handle = await self._submit_with_audit(spec)
            status = await self._poll_to_terminal(handle, spec)
            artifacts = await self._collect_artifacts(handle, spec, status)
            duration_ms = int((self.clock() - started) * 1000)
            return self._success(spec, handle, status, artifacts, duration_ms)
        except SandboxError as exc:
            duration_ms = int((self.clock() - started) * 1000)
            await self._audit(spec, "failed", duration_ms, error=exc)
            return self._failure(spec, exc, duration_ms)

    async def _submit_with_audit(self, spec: SandboxJobSpec) -> SandboxJobHandle:
        try:
            handle = await self.client.submit(spec)
        except SandboxError:
            raise
        except Exception as exc:
            raise SandboxSubmitError(
                f"sandbox submit failed: {exc}",
                details={"skill_id": spec.skill_id},
            ) from exc
        await self._audit(spec, "submitted", 0, job_id=handle.job_id)
        return handle

    async def _require_approval(self, spec: SandboxJobSpec) -> None:
        if self.approval_checker is None:
            raise SandboxPermissionDenied(
                f"destructive skill {spec.skill_id!r} requires approval but no checker is configured"
            )
        approved = await self.approval_checker(spec)
        if not approved:
            raise SandboxPermissionDenied(f"user approval rejected for skill {spec.skill_id!r}")

    async def _poll_to_terminal(self, handle: SandboxJobHandle, spec: SandboxJobSpec) -> SandboxJobStatus:
        deadline = self.clock() + spec.resource_limits.timeout_seconds
        backoff = self.poll_min_seconds
        last_state: SandboxJobState | None = None
        while True:
            status = await self.client.poll(handle)
            if status.state != last_state:
                await self._audit(
                    spec,
                    f"transition:{status.state.value}",
                    0,
                    job_id=handle.job_id,
                )
                last_state = status.state
            if status.state.is_terminal:
                if status.state == SandboxJobState.FAILED:
                    raise SandboxJobFailed(
                        status.message or "sandbox job failed",
                        details={
                            "job_id": handle.job_id,
                            "exit_code": status.exit_code,
                        },
                    )
                return status
            if self.clock() >= deadline:
                await self.client.cancel(handle, reason="timeout")
                raise SandboxTimeout(
                    f"sandbox job {handle.job_id!r} exceeded " f"{spec.resource_limits.timeout_seconds}s",
                    details={"job_id": handle.job_id},
                )
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, self.poll_max_seconds)

    async def _collect_artifacts(
        self,
        handle: SandboxJobHandle,
        spec: SandboxJobSpec,
        status: SandboxJobStatus,
    ) -> list[SandboxArtifact]:
        artifacts = list(status.artifacts)
        if not artifacts:
            artifacts = await self.client.fetch_artifacts(handle)
        missing = [name for name in spec.expected_artifacts if not any(a.name == name for a in artifacts)]
        if missing:
            raise SandboxArtifactMissing(
                f"missing expected artifacts: {missing}",
                details={"job_id": handle.job_id, "missing": missing},
            )
        oversized = [
            a.name
            for a in artifacts
            if spec.resource_limits.max_artifact_bytes and a.size_bytes > spec.resource_limits.max_artifact_bytes
        ]
        if oversized:
            raise SandboxArtifactMissing(
                f"artifacts exceed size limit: {oversized}",
                details={"job_id": handle.job_id, "oversized": oversized},
            )
        return artifacts

    def _success(
        self,
        spec: SandboxJobSpec,
        handle: SandboxJobHandle,
        status: SandboxJobStatus,
        artifacts: list[SandboxArtifact],
        duration_ms: int,
    ) -> dict[str, Any]:
        artifact_id = f"sandbox::{handle.job_id}"
        return build_adapter_result(
            state="completed",
            result=status.message or "ok",
            artifact_id=artifact_id,
            sources=[
                SourceRef(
                    source_id=spec.skill_id,
                    source_type="sandbox_skill",
                    account_id=spec.account_id,
                    user_id=spec.user_id,
                    metadata={"job_id": handle.job_id, "backend": handle.backend},
                )
            ],
            artifacts=[
                ArtifactRef(
                    artifact_id=a.artifact_id,
                    kind=a.kind,
                    name=a.name,
                    source_id=spec.skill_id,
                    idriver_path=a.idriver_path,
                    size_bytes=a.size_bytes,
                    metadata={
                        "sha256": a.sha256,
                        "job_id": handle.job_id,
                        "backend": handle.backend,
                    },
                )
                for a in artifacts
            ],
            metadata={
                "job_id": handle.job_id,
                "backend": handle.backend,
                "exit_code": status.exit_code,
                "duration_ms": duration_ms,
                "skill_id": spec.skill_id,
                "trace_id": spec.trace_id,
                "artifact_count": len(artifacts),
                "raw_artifacts": [asdict(a) for a in artifacts],
            },
        )

    def _failure(
        self,
        spec: SandboxJobSpec,
        error: SandboxError,
        duration_ms: int,
    ) -> dict[str, Any]:
        result = build_adapter_error_result(
            message=error.message,
            error_class=error.__class__.__name__,
            error_code=error.code,
            details=error.details,
        )
        result["metadata"].update(
            {
                "duration_ms": duration_ms,
                "skill_id": spec.skill_id,
                "trace_id": spec.trace_id,
            }
        )
        return result

    async def _audit(
        self,
        spec: SandboxJobSpec,
        status: str,
        duration_ms: int,
        *,
        job_id: str = "",
        error: SandboxError | None = None,
    ) -> None:
        if self.audit_sink is None:
            return
        payload: dict[str, Any] = {
            "event": "sandbox.event",
            "status": status,
            "skill_id": spec.skill_id,
            "account_id": spec.account_id,
            "user_id": spec.user_id,
            "session_id": spec.session_id,
            "task_id": spec.task_id,
            "step_id": spec.step_id,
            "trace_id": spec.trace_id,
            "duration_ms": duration_ms,
            "job_id": job_id,
        }
        if error is not None:
            payload["error_class"] = error.__class__.__name__
            payload["error_code"] = error.code
        try:
            await self.audit_sink(payload)
        except Exception:  # pragma: no cover - audit is best-effort
            pass
