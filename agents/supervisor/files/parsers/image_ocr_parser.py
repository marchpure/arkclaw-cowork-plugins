from __future__ import annotations

import io

from ..chunker import ParsedDocument, ParsedImage, ParsedPage
from .base import _require

PARSER_NAME = "image_ocr_parser"
MIME_TYPES = (
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/tiff",
    "image/bmp",
    "image/gif",
    "image/webp",
)


class ImageOcrParser:
    """Tesseract-backed OCR for raster images.

    `pytesseract` is the Python wrapper; it requires the `tesseract`
    binary to be installed on the host. We pull image dimensions via
    Pillow so the resulting `ParsedImage` carries a bbox that covers
    the whole image (citations can later be tightened by a layout-aware
    parser).
    """

    def __init__(self) -> None:
        self._pytesseract = _require(PARSER_NAME, "pytesseract")
        self._pil = _require(PARSER_NAME, "PIL.Image")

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
        image = self._pil.open(io.BytesIO(data))
        text = self._pytesseract.image_to_string(image) or ""
        width, height = image.size
        bbox = (0.0, 0.0, float(width), float(height))
        rendered_image = ParsedImage(
            image_id="page-1-image",
            ocr_text=text,
            bbox=bbox,
        )
        page = ParsedPage(page=1, text="", images=(rendered_image,))
        return ParsedDocument(
            pages=[page],
            metadata={"mime_type": mime_type, "parser": PARSER_NAME, "width": width, "height": height},
        )


def make() -> ImageOcrParser:
    return ImageOcrParser()
