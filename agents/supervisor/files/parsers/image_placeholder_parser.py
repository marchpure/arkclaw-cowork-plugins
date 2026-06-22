"""Fallback parser for image/* uploads that don't need OCR-at-ingest.

`image_ocr_parser` requires pytesseract + the tesseract binary, which is
heavy to install and unnecessary when the user plans to read the image
through a multimodal LLM (Volcano ARK Doubao-Vision, GPT-4V, …) at query
time. Without ANY parser registered for `image/png` / `image/jpeg`, the
ingest pipeline raises `NoParserError` and the file ends up
`PARSE_FAILED` — exactly the bug `demo_chart.png` hit on a host with no
tesseract.

This parser registers as a sink for the common image MIME types and
returns a minimal `ParsedDocument` with one empty page. The chunker
emits zero text chunks (no body), so the index stays clean, but the
lifecycle reaches `INDEXED` and downstream `multimodal_adapter` can
fetch the bytes via `metadata_store.get()` whenever the user actually
asks about the image. No OCR is performed here.

When pytesseract IS available, `build_extended_registry` registers the
real `image_ocr_parser` BEFORE this stub, so the OCR path wins for
people who installed the deps. This parser is purely a "don't fail the
upload" guarantee for the bare-bones environment.
"""

from __future__ import annotations

from ..chunker import ParsedDocument, ParsedImage, ParsedPage

PARSER_NAME = "image_placeholder_parser"
MIME_TYPES = (
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/tiff",
    "image/bmp",
    "image/gif",
    "image/webp",
)


class ImagePlaceholderParser:
    def supports(self, mime_type: str) -> bool:
        return (mime_type or "").lower() in MIME_TYPES

    async def parse(
        self,
        *,
        mime_type: str,
        idriver_path: str,
        raw_bytes: bytes | None = None,
    ) -> ParsedDocument:
        # Empty image stub: the multimodal adapter loads bytes on-demand
        # at query time, so we don't need to do anything here. Keeping a
        # `ParsedImage` entry on the page leaves a hook for citation
        # rendering (multimodal returns "page 1 image: ..." references).
        rendered_image = ParsedImage(
            image_id="page-1-image",
            ocr_text="",
            bbox=None,
        )
        page = ParsedPage(page=1, text="", images=(rendered_image,))
        return ParsedDocument(
            pages=[page],
            metadata={"mime_type": mime_type, "parser": PARSER_NAME},
        )


def make() -> ImagePlaceholderParser:
    # No optional dependency to gate on — this parser must always work.
    return ImagePlaceholderParser()
