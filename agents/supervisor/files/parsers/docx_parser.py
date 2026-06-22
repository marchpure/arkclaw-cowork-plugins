from __future__ import annotations

import io

from ..chunker import ParsedDocument, ParsedPage, ParsedTable
from ..parser import render_table_as_text
from .base import _require

PARSER_NAME = "docx_parser"
MIME_TYPES = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
)


class DocxFileParser:
    """DOCX parser backed by `python-docx`.

    DOCX has no native pagination, so the whole document is emitted as page 1.
    Tables are kept as separate `ParsedTable` entries so the chunker can
    represent them with `media_kind="table"`.
    """

    def __init__(self) -> None:
        self._docx = _require(PARSER_NAME, "docx")

    def supports(self, mime_type: str) -> bool:
        return (mime_type or "").lower() in MIME_TYPES

    async def parse(
        self,
        *,
        mime_type: str,
        idriver_path: str,
        raw_bytes: bytes | None = None,
    ) -> ParsedDocument:
        if raw_bytes is not None:
            source = io.BytesIO(raw_bytes)
        else:
            source = idriver_path
        document = self._docx.Document(source)

        paragraphs = [p.text for p in document.paragraphs if p.text.strip()]
        body_text = "\n\n".join(paragraphs)
        tables: list[ParsedTable] = []
        for index, table in enumerate(document.tables, start=1):
            rows = [[cell.text for cell in row.cells] for row in table.rows]
            tables.append(
                ParsedTable(
                    table_id=f"docx-table-{index}",
                    rendered_text=render_table_as_text(rows),
                )
            )

        page = ParsedPage(page=1, text=body_text, tables=tuple(tables))
        return ParsedDocument(
            pages=[page],
            metadata={"mime_type": mime_type, "parser": PARSER_NAME},
        )


def make() -> DocxFileParser:
    return DocxFileParser()
