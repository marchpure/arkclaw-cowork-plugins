from __future__ import annotations

import io

from ..chunker import ParsedDocument, ParsedPage
from .base import _require

PARSER_NAME = "pptx_parser"
MIME_TYPES = (
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.ms-powerpoint",
)


class PptxFileParser:
    """PPTX parser backed by `python-pptx`.

    Each slide becomes a `ParsedPage` so citations carry the slide number
    naturally; text frames and table cells are flattened into the page body.
    """

    def __init__(self) -> None:
        self._pptx = _require(PARSER_NAME, "pptx")

    def supports(self, mime_type: str) -> bool:
        return (mime_type or "").lower() in MIME_TYPES

    async def parse(
        self,
        *,
        mime_type: str,
        idriver_path: str,
        raw_bytes: bytes | None = None,
    ) -> ParsedDocument:
        source = io.BytesIO(raw_bytes) if raw_bytes is not None else idriver_path
        presentation = self._pptx.Presentation(source)

        pages: list[ParsedPage] = []
        for index, slide in enumerate(presentation.slides, start=1):
            blocks: list[str] = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    for paragraph in shape.text_frame.paragraphs:
                        text = "".join(run.text for run in paragraph.runs).strip()
                        if text:
                            blocks.append(text)
                if shape.has_table:
                    for row in shape.table.rows:
                        cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                        if cells:
                            blocks.append(" | ".join(cells))
            pages.append(ParsedPage(page=index, text="\n\n".join(blocks)))
        return ParsedDocument(
            pages=pages,
            metadata={"mime_type": mime_type, "parser": PARSER_NAME, "slide_count": len(pages)},
        )


def make() -> PptxFileParser:
    return PptxFileParser()
