from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx

from .errors import SandboxSubmitError
from .models import (
    SandboxArtifact,
    SandboxJobHandle,
    SandboxJobSpec,
    SandboxJobState,
    SandboxJobStatus,
)


@dataclass
class HTTPSandboxClient:
    base_url: str = ""
    api_key_ref: str = ""
    timeout_seconds: float = 30.0
    backend_name: str = "http"
    _client_factory: Any = None

    def _resolve_token(self) -> str:
        if not self.api_key_ref:
            return ""
        if self.api_key_ref.startswith("env://"):
            return os.getenv(self.api_key_ref[len("env://") :], "") or ""
        return os.getenv(self.api_key_ref, "") or ""

    def _build_client(self) -> httpx.AsyncClient:
        if self._client_factory is not None:
            return self._client_factory()
        headers = {"Content-Type": "application/json"}
        token = self._resolve_token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(self.timeout_seconds),
            headers=headers,
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_payload: dict | None = None,
    ) -> dict[str, Any]:
        client = self._build_client()
        try:
            try:
                response = await client.request(method, path, json=json_payload)
            except httpx.HTTPError as exc:
                raise SandboxSubmitError(
                    f"sandbox transport error: {exc}",
                    details={"path": path, "method": method},
                ) from exc
        finally:
            await client.aclose()

        if response.status_code >= 400:
            raise SandboxSubmitError(
                f"sandbox http {response.status_code}",
                details={
                    "path": path,
                    "status": response.status_code,
                    "body": response.text[:512],
                },
            )
        try:
            return response.json()
        except json.JSONDecodeError as exc:
            raise SandboxSubmitError(
                "sandbox returned non-JSON body",
                details={"path": path, "snippet": response.text[:256]},
            ) from exc

    async def submit(self, spec: SandboxJobSpec) -> SandboxJobHandle:
        payload = {
            "skill_id": spec.skill_id,
            "inputs": spec.inputs,
            "account_id": spec.account_id,
            "user_id": spec.user_id,
            "session_id": spec.session_id,
            "task_id": spec.task_id,
            "step_id": spec.step_id,
            "trace_id": spec.trace_id,
            "idriver_workdir": spec.idriver_workdir,
            "expected_artifacts": list(spec.expected_artifacts),
            "destructive": spec.destructive,
            "require_approval": spec.require_approval,
            "metadata": dict(spec.metadata or {}),
            "resource_limits": {
                "cpu": spec.resource_limits.cpu,
                "memory_mb": spec.resource_limits.memory_mb,
                "timeout_seconds": spec.resource_limits.timeout_seconds,
                "max_artifact_bytes": spec.resource_limits.max_artifact_bytes,
                "network_egress": list(spec.resource_limits.network_egress),
            },
        }
        body = await self._request("POST", "/jobs", json_payload=payload)
        job_id = str(body.get("job_id") or "")
        if not job_id:
            raise SandboxSubmitError(
                "sandbox response missing job_id",
                details={"body": body},
            )
        return SandboxJobHandle(
            job_id=job_id,
            backend=self.backend_name,
            submitted_at=datetime.now(timezone.utc),
            spec=spec,
        )

    async def poll(self, handle: SandboxJobHandle) -> SandboxJobStatus:
        body = await self._request("GET", f"/jobs/{handle.job_id}")
        return _parse_status(handle.job_id, body)

    async def fetch_artifacts(self, handle: SandboxJobHandle) -> list[SandboxArtifact]:
        body = await self._request("GET", f"/jobs/{handle.job_id}/artifacts")
        items = body.get("artifacts") or []
        if not isinstance(items, list):
            return []
        return [_parse_artifact(item) for item in items if isinstance(item, dict)]

    async def cancel(self, handle: SandboxJobHandle, *, reason: str = "") -> None:
        await self._request(
            "POST",
            f"/jobs/{handle.job_id}/cancel",
            json_payload={"reason": reason},
        )

    async def aclose(self) -> None:
        return None


def _parse_status(job_id: str, body: dict) -> SandboxJobStatus:
    state_raw = str(body.get("state") or "queued").lower()
    try:
        state = SandboxJobState(state_raw)
    except ValueError:
        state = SandboxJobState.FAILED
    artifacts = body.get("artifacts") or []
    if not isinstance(artifacts, list):
        artifacts = []
    logs_tail = body.get("logs_tail") or []
    if not isinstance(logs_tail, list):
        logs_tail = []
    return SandboxJobStatus(
        job_id=job_id,
        state=state,
        progress=float(body.get("progress") or 0.0),
        exit_code=body.get("exit_code"),
        started_at=_parse_dt(body.get("started_at")),
        completed_at=_parse_dt(body.get("completed_at")),
        message=str(body.get("message") or ""),
        artifacts=tuple(_parse_artifact(item) for item in artifacts if isinstance(item, dict)),
        logs_tail=tuple(str(line) for line in logs_tail),
    )


def _parse_artifact(payload: dict) -> SandboxArtifact:
    return SandboxArtifact(
        artifact_id=str(payload.get("artifact_id") or ""),
        kind=str(payload.get("kind") or "file"),
        name=str(payload.get("name") or ""),
        idriver_path=str(payload.get("idriver_path") or ""),
        size_bytes=int(payload.get("size_bytes") or 0),
        sha256=str(payload.get("sha256") or ""),
        mime_type=str(payload.get("mime_type") or ""),
        metadata=dict(payload.get("metadata") or {}),
    )


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
