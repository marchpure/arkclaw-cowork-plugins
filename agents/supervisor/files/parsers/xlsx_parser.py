from __future__ import annotations

import io

from ..chunker import ParsedDocument, ParsedPage, ParsedTable
from ..parser import render_table_as_text
from .base import _require

PARSER_NAME = "xlsx_parser"
MIME_TYPES = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
)


class XlsxFileParser:
    """XLSX parser backed by `openpyxl`.

    Each sheet becomes a `ParsedPage` whose `tables` list holds a single
    rendered table so citations naturally carry the sheet name (via
    `cell_range`) and the table_id.
    """

    def __init__(self) -> None:
        self._openpyxl = _require(PARSER_NAME, "openpyxl")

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
        workbook = self._openpyxl.load_workbook(source, data_only=True)

        pages: list[ParsedPage] = []
        for index, sheet_name in enumerate(workbook.sheetnames, start=1):
            sheet = workbook[sheet_name]
            rows = [[_normalize_cell(cell.value) for cell in row] for row in sheet.iter_rows(values_only=False)]
            rendered = render_table_as_text(rows) if rows else ""
            if not rendered.strip():
                pages.append(ParsedPage(page=index, text=""))
                continue
            cell_range = sheet.dimensions or ""
            table = ParsedTable(
                table_id=f"xlsx-{sheet_name}",
                rendered_text=rendered,
                cell_range=f"{sheet_name}!{cell_range}",
            )
            pages.append(ParsedPage(page=index, text="", tables=(table,)))
        return ParsedDocument(
            pages=pages,
            metadata={"mime_type": mime_type, "parser": PARSER_NAME, "sheet_count": len(pages)},
        )


def _normalize_cell(value: object) -> str:
    if value is None:
        return ""
    return str(value)


def make() -> XlsxFileParser:
    return XlsxFileParser()
