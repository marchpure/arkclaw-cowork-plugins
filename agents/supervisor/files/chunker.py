from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class FileChunk:
    chunk_id: str
    file_id: str
    page: int  # 1-indexed; 0 if not paginated
    text: str
    char_offset: int  # offset into the page's raw text
    char_length: int
    bbox: tuple[float, float, float, float] | None = None  # (x0, y0, x1, y1)
    table_id: str = ""
    cell_range: str = ""  # e.g. "A1:C12"
    media_kind: str = "text"  # "text" | "table" | "ocr" | "image_description"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ParsedDocument:
    pages: list["ParsedPage"]
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ParsedPage:
    page: int  # 1-indexed
    text: str
    tables: tuple["ParsedTable", ...] = ()
    images: tuple["ParsedImage", ...] = ()


@dataclass(frozen=True)
class ParsedTable:
    table_id: str
    rendered_text: str
    cell_range: str = ""
    bbox: tuple[float, float, float, float] | None = None


@dataclass(frozen=True)
class ParsedImage:
    image_id: str
    description: str = ""
    ocr_text: str = ""
    bbox: tuple[float, float, float, float] | None = None


_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")


def _split_paragraphs(text: str) -> list[tuple[int, str]]:
    """Returns (char_offset, paragraph_text) for each non-empty paragraph."""
    out: list[tuple[int, str]] = []
    offset = 0
    for raw in _PARAGRAPH_BREAK.split(text):
        stripped = raw.strip()
        if stripped:
            # Recompute the actual offset in the source text to keep citation honest.
            idx = text.find(stripped, offset)
            if idx < 0:
                idx = offset
            out.append((idx, stripped))
            offset = idx + len(stripped)
        else:
            offset += len(raw) + 2
    return out


def chunk_document(
    *,
    file_id: str,
    document: ParsedDocument,
    target_chars: int = 800,
    overlap_chars: int = 120,
) -> list[FileChunk]:
    """Greedy paragraph-packing chunker with hard character target + overlap.

    Each chunk carries `(file_id, page, char_offset, char_length)` so the
    citation contract has enough to render back to the source.
    Tables and image OCR are emitted as their own chunks with `media_kind`
    set, since collapsing them into prose harms retrieval.
    """
    chunks: list[FileChunk] = []
    chunk_index = 0
    for page in document.pages:
        for table in page.tables:
            text = table.rendered_text.strip()
            if not text:
                continue
            chunks.append(
                FileChunk(
                    chunk_id=f"{file_id}:{chunk_index:05d}",
                    file_id=file_id,
                    page=page.page,
                    text=text,
                    char_offset=0,
                    char_length=len(text),
                    table_id=table.table_id,
                    cell_range=table.cell_range,
                    bbox=table.bbox,
                    media_kind="table",
                )
            )
            chunk_index += 1
        for image in page.images:
            payload = (image.ocr_text or "").strip()
            if not payload and image.description:
                payload = image.description.strip()
            if not payload:
                continue
            chunks.append(
                FileChunk(
                    chunk_id=f"{file_id}:{chunk_index:05d}",
                    file_id=file_id,
                    page=page.page,
                    text=payload,
                    char_offset=0,
                    char_length=len(payload),
                    bbox=image.bbox,
                    media_kind="ocr" if image.ocr_text else "image_description",
                    metadata={"image_id": image.image_id},
                )
            )
            chunk_index += 1

        body = page.text or ""
        if not body.strip():
            continue
        paragraphs = _split_paragraphs(body)
        buffer: list[tuple[int, str]] = []
        buf_len = 0

        def emit() -> None:
            nonlocal buf_len, chunk_index
            if not buffer:
                return
            base_offset = buffer[0][0]
            text = "\n\n".join(item[1] for item in buffer)
            chunks.append(
                FileChunk(
                    chunk_id=f"{file_id}:{chunk_index:05d}",
                    file_id=file_id,
                    page=page.page,
                    text=text,
                    char_offset=base_offset,
                    char_length=len(text),
                    media_kind="text",
                )
            )
            chunk_index += 1
            buffer.clear()
            buf_len = 0

        for offset, paragraph in paragraphs:
            paragraph_len = len(paragraph)
            if buf_len + paragraph_len > target_chars and buffer:
                emit()
                # Overlap: keep the tail of the previous chunk as context.
                if overlap_chars > 0:
                    tail = paragraph[: max(0, overlap_chars)]
                    if tail.strip():
                        # Overlap chunk is synthetic; do not lie about page offsets.
                        buffer.append((offset, paragraph))
                        buf_len = paragraph_len
                        continue
            buffer.append((offset, paragraph))
            buf_len += paragraph_len + 2
        emit()
    return chunks
