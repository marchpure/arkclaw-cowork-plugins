from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

REQUIRED_ADAPTER_CONTEXT_FIELDS = (
    "account_id",
    "user_id",
    "session_id",
    "task_id",
    "step_id",
)


class AdapterContractError(ValueError):
    """Raised when an adapter call is missing tenant/runtime identity."""


def require_adapter_context(subject: Any, *, adapter_name: str) -> None:
    """Validate the tenant-safe context every adapter must receive.

    多租户系统里，adapter 是最靠近外部系统 / sandbox / 文件索引的边界。
    这里统一要求 account_id、user_id、session_id、task_id、step_id 非空，
    避免某个新 adapter 漏校验后用空作用域查询或执行越权任务。
    """

    missing = [
        field_name
        for field_name in REQUIRED_ADAPTER_CONTEXT_FIELDS
        if not str(_read_field(subject, field_name) or "").strip()
    ]
    if missing:
        raise AdapterContractError(
            f"{adapter_name} adapter context missing required field(s): " f"{', '.join(missing)}"
        )


def _read_field(subject: Any, field_name: str) -> Any:
    if isinstance(subject, dict):
        return subject.get(field_name)
    return getattr(subject, field_name, None)


@dataclass(frozen=True)
class SourceRef:
    source_id: str
    source_type: str
    title: str = ""
    uri: str = ""
    account_id: str = ""
    user_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "source_id": self.source_id,
            "source_type": self.source_type,
        }
        if self.title:
            payload["title"] = self.title
        if self.uri:
            payload["uri"] = self.uri
        if self.account_id:
            payload["account_id"] = self.account_id
        if self.user_id:
            payload["user_id"] = self.user_id
        if self.metadata:
            payload["metadata"] = dict(self.metadata)
        return payload


@dataclass(frozen=True)
class CitationRef:
    source_id: str
    source_type: str
    snippet: str
    citation_id: str = ""
    page: int | None = None
    char_offset: int | None = None
    char_length: int | None = None
    bbox: list[float] | None = None
    score: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "source_id": self.source_id,
            "source_type": self.source_type,
            "snippet": self.snippet,
        }
        if self.citation_id:
            payload["citation_id"] = self.citation_id
        if self.source_type == "file":
            # 兼容既有前端和测试里的 file_id 字段，同时保留通用 source_id。
            payload["file_id"] = self.source_id
        if self.page is not None:
            payload["page"] = self.page
        if self.char_offset is not None:
            payload["char_offset"] = self.char_offset
        if self.char_length is not None:
            payload["char_length"] = self.char_length
        if self.bbox is not None:
            payload["bbox"] = list(self.bbox)
        if self.score is not None:
            payload["score"] = self.score
        payload.update(dict(self.metadata))
        return payload


@dataclass(frozen=True)
class ArtifactRef:
    artifact_id: str
    kind: str
    name: str = ""
    source_id: str = ""
    uri: str = ""
    idriver_path: str = ""
    mime_type: str = ""
    size_bytes: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "artifact_id": self.artifact_id,
            "kind": self.kind,
        }
        if self.name:
            payload["name"] = self.name
        if self.source_id:
            payload["source_id"] = self.source_id
        if self.uri:
            payload["uri"] = self.uri
        if self.idriver_path:
            payload["idriver_path"] = self.idriver_path
        if self.mime_type:
            payload["mime_type"] = self.mime_type
        if self.size_bytes is not None:
            payload["size_bytes"] = self.size_bytes
        if self.metadata:
            payload["metadata"] = dict(self.metadata)
        return payload


def build_adapter_result(
    *,
    state: str,
    result: str,
    artifact_id: str = "",
    sources: list[SourceRef | dict[str, Any]] | None = None,
    citations: list[CitationRef | dict[str, Any]] | None = None,
    artifacts: list[ArtifactRef | dict[str, Any]] | None = None,
    metadata: dict[str, Any] | None = None,
    a2a_task_id: str = "",
) -> dict[str, Any]:
    """Return the legacy executor envelope plus normalized metadata fields."""

    source_payloads = [_coerce_source(item) for item in sources or []]
    citation_payloads = [_coerce_citation(item) for item in citations or []]
    artifact_payloads = [_coerce_artifact(item) for item in artifacts or []]
    normalized_metadata = dict(metadata or {})
    normalized_metadata["sources"] = source_payloads
    normalized_metadata["citations"] = citation_payloads
    normalized_metadata["artifacts"] = artifact_payloads
    return {
        "a2a_task_id": a2a_task_id,
        "state": state,
        "result": result,
        "artifact_id": artifact_id,
        "artifacts": json.dumps(artifact_payloads, ensure_ascii=False),
        "metadata": normalized_metadata,
    }


def build_adapter_error_result(
    *,
    message: str,
    error_class: str,
    error_code: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return build_adapter_result(
        state="failed",
        result=message,
        metadata={
            "error_class": error_class,
            "error_code": error_code,
            "details": dict(details or {}),
        },
    )


def _coerce_source(item: SourceRef | dict[str, Any]) -> dict[str, Any]:
    return item.to_dict() if isinstance(item, SourceRef) else dict(item)


def _coerce_citation(item: CitationRef | dict[str, Any]) -> dict[str, Any]:
    return item.to_dict() if isinstance(item, CitationRef) else dict(item)


def _coerce_artifact(item: ArtifactRef | dict[str, Any]) -> dict[str, Any]:
    return item.to_dict() if isinstance(item, ArtifactRef) else dict(item)


__all__ = [
    "AdapterContractError",
    "ArtifactRef",
    "CitationRef",
    "REQUIRED_ADAPTER_CONTEXT_FIELDS",
    "SourceRef",
    "build_adapter_error_result",
    "build_adapter_result",
    "require_adapter_context",
]
