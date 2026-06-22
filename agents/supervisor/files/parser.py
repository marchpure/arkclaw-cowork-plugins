from __future__ import annotations

from dataclasses import dataclass
from typing import Awaitable, Callable, Protocol

from .chunker import ParsedDocument, ParsedImage, ParsedPage, ParsedTable
from .errors import FileParserError


class FileParser(Protocol):
    """Async, mime-type-specific parser.

    Implementations must read bytes from the supplied iDriver path and
    produce a `ParsedDocument` whose pages are 1-indexed and whose text /
    tables / images carry enough metadata for citation reconstruction.
    """

    def supports(self, mime_type: str) -> bool: ...

    async def parse(
        self,
        *,
        mime_type: str,
        idriver_path: str,
        raw_bytes: bytes | None = None,
    ) -> ParsedDocument: ...


@dataclass
class ParserRegistry:
    parsers: list[FileParser]

    def parser_for(self, mime_type: str) -> FileParser:
        for parser in self.parsers:
            if parser.supports(mime_type):
                return parser
        raise FileParserError(
            f"no parser registered for mime_type {mime_type!r}",
            details={"mime_type": mime_type},
        )

    async def parse(
        self,
        *,
        mime_type: str,
        idriver_path: str,
        raw_bytes: bytes | None = None,
    ) -> ParsedDocument:
        parser = self.parser_for(mime_type)
        return await parser.parse(
            mime_type=mime_type,
            idriver_path=idriver_path,
            raw_bytes=raw_bytes,
        )


# ---------- Built-in parsers ---------------------------------------------------


class _BaseTextParser:
    """Reads raw bytes (or decodes them) and splits on form-feed (\f) as pages."""

    mime_prefixes: tuple[str, ...] = ()
    extensions: tuple[str, ...] = ()

    def supports(self, mime_type: str) -> bool:
        mt = (mime_type or "").lower()
        if any(mt.startswith(prefix) for prefix in self.mime_prefixes):
            return True
        return any(mt.endswith(ext) for ext in self.extensions)

    async def parse(
        self,
        *,
        mime_type: str,
        idriver_path: str,
        raw_bytes: bytes | None = None,
    ) -> ParsedDocument:
        if raw_bytes is None:
            with open(idriver_path, "rb") as handle:
                raw_bytes = handle.read()
        text = raw_bytes.decode("utf-8", errors="replace")
        # Form-feed (\f) is the de-facto page break in plain text exports;
        # if the source has none, the entire document is treated as one page.
        page_texts = text.split("\f") if "\f" in text else [text]
        pages = [ParsedPage(page=i + 1, text=body) for i, body in enumerate(page_texts)]
        return ParsedDocument(
            pages=pages,
            metadata={"mime_type": mime_type, "parser": self.__class__.__name__},
        )


class PlainTextParser(_BaseTextParser):
    mime_prefixes = ("text/plain", "application/octet-stream")
    extensions = (".txt", ".log", ".csv")


class MarkdownParser(_BaseTextParser):
    mime_prefixes = ("text/markdown", "text/x-markdown")
    extensions = (".md", ".markdown")


@dataclass
class CallableParser:
    """Adapter that wraps a user-supplied async callable into a `FileParser`.

    Use this when you have an external parser (Marker / LlamaParse / pdfplumber
    + a wrapper) and don't want to subclass anything.
    """

    name: str
    mime_types: tuple[str, ...]
    handler: Callable[..., Awaitable[ParsedDocument]]

    def supports(self, mime_type: str) -> bool:
        return (mime_type or "").lower() in {m.lower() for m in self.mime_types}

    async def parse(
        self,
        *,
        mime_type: str,
        idriver_path: str,
        raw_bytes: bytes | None = None,
    ) -> ParsedDocument:
        return await self.handler(mime_type=mime_type, idriver_path=idriver_path, raw_bytes=raw_bytes)


def build_default_registry() -> ParserRegistry:
    """Conservative default: text + markdown only.

    Real PDFs / DOCX / PPTX / XLSX / image OCR are expected to come from
    pluggable parsers, since each has its own heavy dependency tree.
    Register them via `ParserRegistry.parsers.append(...)` at startup.
    """
    return ParserRegistry(parsers=[PlainTextParser(), MarkdownParser()])


# ---------- Helpers ------------------------------------------------------------


def render_table_as_text(rows: list[list[str]]) -> str:
    """Render a 2D table as Markdown-flavoured plain text for embedding."""
    if not rows:
        return ""
    header = rows[0]
    sep = ["---"] * len(header)
    lines = ["| " + " | ".join(_clean_cell(c) for c in header) + " |"]
    lines.append("| " + " | ".join(sep) + " |")
    for row in rows[1:]:
        padded = list(row) + [""] * (len(header) - len(row))
        lines.append("| " + " | ".join(_clean_cell(c) for c in padded[: len(header)]) + " |")
    return "\n".join(lines)


def _clean_cell(value: object) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ").strip()


__all__ = [
    "CallableParser",
    "FileParser",
    "MarkdownParser",
    "ParserRegistry",
    "PlainTextParser",
    "build_default_registry",
    "render_table_as_text",
    "ParsedDocument",
    "ParsedImage",
    "ParsedPage",
    "ParsedTable",
]
