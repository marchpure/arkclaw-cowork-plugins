from __future__ import annotations

import io

from ..chunker import ParsedDocument, ParsedPage
from .base import _require

PARSER_NAME = "pdf_parser"
MIME_TYPES = ("application/pdf",)


class PdfFileParser:
    """PDF text extractor backed by `pypdf`.

    Tables and figures are NOT extracted here — for high-fidelity tables
    plug in a `pdfplumber` / `Marker` based parser through `CallableParser`
    and register it ahead of this one.
    """

    def __init__(self) -> None:
        # Lazy import so the package loads on environments without pypdf.
        self._pypdf = _require(PARSER_NAME, "pypdf")

    def supports(self, mime_type: str) -> bool:
        return (mime_type or "").lower() in MIME_TYPES

    async def parse(
        self,
        *,
        mime_type: str,
        idriver_path: str,
        raw_bytes: bytes | None = None,
    ) -> ParsedDocument:
        data = raw_bytes
        if data is None:
            with open(idriver_path, "rb") as handle:
                data = handle.read()
        reader = self._pypdf.PdfReader(io.BytesIO(data))
        pages = []
        for index, page in enumerate(reader.pages, start=1):
            try:
                text = page.extract_text() or ""
            except Exception:
                text = ""
            pages.append(ParsedPage(page=index, text=text))
        return ParsedDocument(
            pages=pages,
            metadata={"mime_type": mime_type, "parser": PARSER_NAME, "page_count": len(pages)},
        )


def make() -> PdfFileParser:
    return PdfFileParser()
