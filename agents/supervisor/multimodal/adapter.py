"""Multimodal adapter — phase 1.

Phase 1 reuses the file pipeline: image / chart / scanned PDF page →
OCR + description → ParsedImage → chunk → workspace index. The actual
OCR / VQA call is plugged in via a `MultimodalDescriber` so we don't tie
the supervisor to one cloud provider.

Phase 2 (raw image VQA without OCR) is deliberately out of scope; the
interface accepts the hint but routes back to the describer.

Audio / video understanding is not implemented here. The capability type
is reserved but execute() refuses these mime types so callers get a clear
"not supported" rather than silent zero-hit answers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Iterable

from adapter_contract import (
    AdapterContractError,
    ArtifactRef,
    CitationRef,
    SourceRef,
    build_adapter_error_result,
    build_adapter_result,
    require_adapter_context,
)
from capability_registry import AdapterRequest, CapabilityAdapter
from files import (
    ChunkScope,
    FileChunk,
    FileMetadataStore,
    FileRecord,
    ParsedDocument,
    ParsedImage,
    ParsedPage,
    chunk_document,
)
from files.index import ChunkIndex

SUPPORTED_PREFIXES: tuple[str, ...] = (
    "image/",
    "application/pdf",  # multi-page raster source
)

UNSUPPORTED_PREFIXES: tuple[str, ...] = (
    "audio/",
    "video/",
)


@dataclass(frozen=True)
class MultimodalDescription:
    """One observation over an image / page rendered region."""

    text: str  # OCR text or descriptive caption
    page: int = 1  # 1-indexed page for PDFs; 1 for single-image
    bbox: tuple[float, float, float, float] | None = None
    image_id: str = ""
    is_ocr: bool = True  # True if `text` is OCR; False if VQA caption


class MultimodalDescriber:
    """Producer of `MultimodalDescription` items.

    Implementations call OCR / vision-LLM providers; the supervisor only
    knows about the abstract output. Returning an empty iterable is legal
    when nothing is recognisable.
    """

    async def describe(
        self,
        *,
        record: FileRecord,
        raw_bytes: bytes | None = None,
        hint: str = "",
    ) -> Iterable[MultimodalDescription]:
        raise NotImplementedError


@dataclass
class StubDescriber(MultimodalDescriber):
    """Test-friendly describer that yields canned descriptions.

    Real deployments should swap in a Tesseract / cloud-OCR / multimodal-LLM
    backed implementation behind the same interface.
    """

    descriptions: list[MultimodalDescription] = field(default_factory=list)

    async def describe(
        self,
        *,
        record: FileRecord,
        raw_bytes: bytes | None = None,
        hint: str = "",
    ) -> Iterable[MultimodalDescription]:
        return list(self.descriptions)


AuditSink = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass
class MultimodalAdapter:
    metadata_store: FileMetadataStore
    chunk_index: ChunkIndex
    describer: MultimodalDescriber
    audit_sink: AuditSink | None = None

    async def execute(self, request: AdapterRequest) -> dict[str, Any]:
        try:
            require_adapter_context(request, adapter_name="multimodal")
        except AdapterContractError as exc:
            return self._fail(
                str(exc),
                error_class="AdapterContractError",
                error_code="adapter_context_invalid",
            )
        metadata = dict(request.metadata or {})
        file_id = str(metadata.get("file_id") or "").strip()
        if not file_id:
            # Orchestrator already tried to auto-bind an image (current
            # session first, then user-wide). If file_id is STILL missing
            # here, the user genuinely has no images uploaded anywhere.
            return self._fail("你当前账号下还没有上传过图片，请先上传一张图片（建议 ≥14×14px）再提问。")
        try:
            record = self.metadata_store.get(
                file_id=file_id,
                account_id=request.account_id,
                user_id=request.user_id,
            )
        except Exception as exc:
            return self._fail(str(exc))

        if _is_unsupported(record.mime_type):
            return self._fail(
                f"mime_type {record.mime_type!r} not supported by multimodal phase 1",
            )
        if not _is_supported(record.mime_type):
            return self._fail(
                f"mime_type {record.mime_type!r} not handled by multimodal adapter",
            )

        # `hint` is the prompt the vision model sees alongside the image.
        # Fall back to the user's question (and root goal) so the model
        # actually knows what to look for — without this, the prompt is
        # generic and the model often returns empty content on small or
        # ambiguous images.
        question = str(metadata.get("question") or request.task_prompt or "").strip()
        hint = str(metadata.get("hint") or "").strip() or question or request.root_goal
        raw_bytes = metadata.get("raw_bytes") if isinstance(metadata.get("raw_bytes"), bytes) else None
        try:
            descriptions = list(
                await self.describer.describe(
                    record=record,
                    raw_bytes=raw_bytes,
                    hint=hint,
                )
            )
        except Exception as exc:
            return self._fail(f"describer failed: {exc}")

        chunks = self._descriptions_to_chunks(file_id=file_id, descriptions=descriptions)
        if chunks:
            self.chunk_index.upsert(
                account_id=request.account_id,
                user_id=request.user_id,
                chunks=chunks,
                session_id=request.session_id,
            )

        # `question` was computed above for hint resolution; re-bind here
        # so the retrieval / summary paths see the same value.
        retrieved: list[FileChunk] = []
        if question:
            hits = self.chunk_index.search(
                query=question,
                scope=ChunkScope(
                    account_id=request.account_id,
                    user_id=request.user_id,
                    file_ids=frozenset({file_id}),
                    media_kinds=frozenset({"ocr", "image_description"}),
                ),
                top_k=int(metadata.get("top_k") or 5),
            )
            retrieved = [hit.chunk for hit in hits]

        await self._audit(
            request,
            status="completed",
            description_count=len(descriptions),
            retrieval_count=len(retrieved),
        )
        auto_bind_notice = str(metadata.get("auto_bind_notice") or "").strip()
        return self._success(
            request,
            file_id,
            question,
            descriptions,
            retrieved,
            record_mime=record.mime_type,
            auto_bind_notice=auto_bind_notice,
        )

    def _descriptions_to_chunks(
        self,
        *,
        file_id: str,
        descriptions: list[MultimodalDescription],
    ) -> list[FileChunk]:
        if not descriptions:
            return []
        by_page: dict[int, list[ParsedImage]] = {}
        for index, item in enumerate(descriptions):
            entry = ParsedImage(
                image_id=item.image_id or f"img-{index:04d}",
                description="" if item.is_ocr else item.text,
                ocr_text=item.text if item.is_ocr else "",
                bbox=item.bbox,
            )
            by_page.setdefault(item.page, []).append(entry)
        pages = [ParsedPage(page=page, text="", images=tuple(items)) for page, items in sorted(by_page.items())]
        document = ParsedDocument(pages=pages, metadata={"source": "multimodal"})
        return chunk_document(file_id=file_id, document=document)

    def _success(
        self,
        request: AdapterRequest,
        file_id: str,
        question: str,
        descriptions: list[MultimodalDescription],
        retrieved: list[FileChunk],
        record_mime: str = "",
        *,
        auto_bind_notice: str = "",
    ) -> dict[str, Any]:
        citations = [
            CitationRef(
                source_id=chunk.file_id,
                source_type="file",
                citation_id=chunk.chunk_id,
                page=chunk.page,
                bbox=list(chunk.bbox) if chunk.bbox else None,
                snippet=chunk.text if len(chunk.text) < 280 else chunk.text[:277] + "...",
                metadata={
                    "media_kind": chunk.media_kind,
                    "chunk_id": chunk.chunk_id,
                },
            ).to_dict()
            for chunk in retrieved
        ]
        sources = [
            SourceRef(
                source_id=file_id,
                source_type="file",
                account_id=request.account_id,
                user_id=request.user_id,
                metadata={"session_id": request.session_id, "modality": "visual"},
            )
        ]
        artifact_id = f"multimodal::{file_id}"
        artifacts = [
            ArtifactRef(
                artifact_id=artifact_id,
                kind="multimodal_observation_package",
                name="multimodal_observations.json",
                source_id=file_id,
                metadata={
                    "description_count": len(descriptions),
                    "citation_count": len(citations),
                },
            )
        ]
        payload = {
            "file_id": file_id,
            "question": question,
            "descriptions": [
                {
                    "page": d.page,
                    "bbox": list(d.bbox) if d.bbox else None,
                    "image_id": d.image_id,
                    "is_ocr": d.is_ocr,
                    "text": d.text,
                }
                for d in descriptions
            ],
        }
        summary_text = _summary(
            question,
            descriptions,
            citations,
            file_id=file_id,
            mime_type=record_mime,
            describer_label=type(self.describer).__name__,
        )
        if auto_bind_notice:
            summary_text = f"{auto_bind_notice}\n\n{summary_text}"
        return build_adapter_result(
            state="completed",
            result=summary_text,
            artifact_id=artifact_id,
            sources=sources,
            citations=citations,
            artifacts=artifacts,
            metadata=payload,
        )

    def _fail(
        self,
        message: str,
        *,
        error_class: str = "MultimodalError",
        error_code: str = "multimodal_failed",
    ) -> dict[str, Any]:
        return build_adapter_error_result(
            message=message,
            error_class=error_class,
            error_code=error_code,
        )

    async def _audit(
        self,
        request: AdapterRequest,
        *,
        status: str,
        description_count: int = 0,
        retrieval_count: int = 0,
    ) -> None:
        if self.audit_sink is None:
            return
        payload = {
            "event": "multimodal.call",
            "status": status,
            "account_id": request.account_id,
            "user_id": request.user_id,
            "session_id": request.session_id,
            "task_id": request.task_id,
            "step_id": request.step_id,
            "description_count": description_count,
            "retrieval_count": retrieval_count,
        }
        try:
            await self.audit_sink(payload)
        except Exception:  # pragma: no cover - best effort
            pass


def _is_supported(mime_type: str) -> bool:
    mt = (mime_type or "").lower()
    return any(mt.startswith(prefix) for prefix in SUPPORTED_PREFIXES)


def _is_unsupported(mime_type: str) -> bool:
    mt = (mime_type or "").lower()
    return any(mt.startswith(prefix) for prefix in UNSUPPORTED_PREFIXES)


def _summary(
    question: str,
    descriptions: list[MultimodalDescription],
    citations: list[dict[str, Any]],
    *,
    file_id: str = "",
    mime_type: str = "",
    describer_label: str = "",
) -> str:
    if not descriptions:
        # Empty descriptions can mean any of: model is not vision-capable
        # (returns 4xx silently), image content has nothing recognisable
        # (e.g. the demo seed's 1x1 transparent PNG), or the vision API
        # call failed. Surface the diagnostic context so the user can
        # tell which it is without having to dig through logs.
        hints = [
            "未能识别到视觉内容。",
            f"file_id={file_id}" if file_id else "",
            f"mime={mime_type}" if mime_type else "",
            f"describer={describer_label}" if describer_label else "",
            "",
            "排障入口（按顺序）：",
            (
                "  1. 查 logs/supervisor.warn-error.log 中 `vision describer:` 开头的行，"
                "里面记录了 HTTP 状态码与（脱敏后的）响应 body —— 直接看 ARK 真实返回。"
            ),
            (
                "  2. 检查 MODEL_VISION_API_BASE 是否是支持多模态的端点。"
                "ARK 通用对话端点是 `/api/v3`；某些子路径（如 `/api/coding/v3`）"
                "可能不开放多模态 / image_url。"
            ),
            (
                "  3. 检查 MODEL_VISION_NAME 在当前租户下是否启用了多模态能力。"
                "Doubao Seed 1.5+/2.0+ 系列原生支持图像；早期 chat-only SKU 不支持。"
            ),
            (
                "  4. 图片本身是否有实质内容。/api/demo/seed 的 demo_chart.png "
                "是 1x1 透明 PNG，多数 vision 模型会返回空内容。"
            ),
        ]
        return "\n".join(line for line in hints if line is not None)
    head = f"问题：{question}" if question else "解析到的视觉内容："
    lines = [head]
    for index, item in enumerate(descriptions, start=1):
        tag = "ocr" if item.is_ocr else "caption"
        lines.append(f"{index}. [p{item.page} {tag}] {item.text[:200]}")
    if citations:
        lines.append("引用：")
        for index, c in enumerate(citations, start=1):
            lines.append(f"{index}. {c['file_id']} p{c['page']} :: {c['snippet']}")
    return "\n".join(lines)


class MultimodalExecutorAdapter(CapabilityAdapter):
    def __init__(self, adapter: MultimodalAdapter) -> None:
        self._adapter = adapter

    async def execute(self, request: AdapterRequest) -> dict[str, Any]:
        return await self._adapter.execute(request)


__all__ = [
    "MultimodalAdapter",
    "MultimodalDescriber",
    "MultimodalDescription",
    "MultimodalExecutorAdapter",
    "StubDescriber",
    "SUPPORTED_PREFIXES",
    "UNSUPPORTED_PREFIXES",
]
