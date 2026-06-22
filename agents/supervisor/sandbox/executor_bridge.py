from __future__ import annotations

import uuid
from typing import Any

from capability_registry import AdapterRequest, CapabilityAdapter

from .adapter import SandboxAdapter, SandboxAdapterRequest
from .models import SandboxJobSpec, SandboxResourceLimits


class SandboxExecutorAdapter(CapabilityAdapter):
    """Bridge between executor's AdapterRequest and SandboxAdapter."""

    def __init__(self, sandbox_adapter: SandboxAdapter) -> None:
        self._sandbox = sandbox_adapter

    async def execute(self, request: AdapterRequest) -> dict[str, Any]:
        metadata = dict(request.metadata or {})
        skill_id = metadata.get("skill_id") or metadata.get("skill") or request.capability.name
        inputs = metadata.get("inputs") or {}
        if not isinstance(inputs, dict):
            inputs = {}
        limits_payload = metadata.get("resource_limits") or {}
        if not isinstance(limits_payload, dict):
            limits_payload = {}
        limits = SandboxResourceLimits(
            cpu=limits_payload.get("cpu"),
            memory_mb=limits_payload.get("memory_mb"),
            timeout_seconds=float(limits_payload.get("timeout_seconds", 600.0)),
            max_artifact_bytes=int(limits_payload.get("max_artifact_bytes", 64 * 1024 * 1024)),
            network_egress=tuple(limits_payload.get("network_egress") or ()),
        )
        spec = SandboxJobSpec(
            skill_id=str(skill_id),
            inputs=inputs,
            account_id=request.account_id,
            user_id=request.user_id,
            session_id=request.session_id,
            task_id=request.task_id,
            step_id=request.step_id,
            trace_id=str(metadata.get("trace_id") or uuid.uuid4().hex),
            idriver_workdir=str(metadata.get("idriver_workdir") or ""),
            expected_artifacts=tuple(metadata.get("expected_artifacts") or ()),
            destructive=bool(metadata.get("destructive", False)),
            require_approval=bool(metadata.get("require_approval", False)),
            metadata=metadata,
            resource_limits=limits,
        )
        return await self._sandbox.execute(SandboxAdapterRequest(spec=spec))
