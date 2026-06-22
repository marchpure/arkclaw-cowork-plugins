"""Real, mime-type-specific parsers.

Each module here exposes a `make()` function that either returns a
`FileParser` instance or raises `ParserDependencyMissing` when its
optional Python dependency isn't installed. `build_extended_registry()`
walks every parser and skips the ones that aren't usable, so the
registry quietly degrades to text/markdown-only on bare environments
while picking up real coverage when the libs are present.
"""

from __future__ import annotations

import logging

from ..parser import ParserRegistry, build_default_registry
from .base import ParserDependencyMissing

logger = logging.getLogger(__name__)


def _maybe_register(registry: ParserRegistry, factory) -> str | None:
    try:
        registry.parsers.append(factory())
    except ParserDependencyMissing as exc:
        logger.info("parser skipped: %s", exc.message)
        return exc.parser_name
    return None


def build_extended_registry() -> tuple[ParserRegistry, list[str]]:
    """Build a registry containing text/markdown + every parser whose
    optional dependency is installed. Returns (registry, list_of_skipped_names).
    """
    registry = build_default_registry()
    skipped: list[str] = []

    from . import (
        docx_parser,
        image_ocr_parser,
        image_placeholder_parser,
        pdf_parser,
        pptx_parser,
        xlsx_parser,
    )

    # Order matters — ParserRegistry returns the FIRST parser that
    # supports a MIME type. We try image_ocr_parser before
    # image_placeholder_parser so an environment with pytesseract gets
    # real OCR, while a bare-bones host falls through to the
    # placeholder (file lands as INDEXED with 0 chunks, multimodal
    # adapter can still read it at query time via Vision LLM).
    for module in (
        pdf_parser,
        docx_parser,
        pptx_parser,
        xlsx_parser,
        image_ocr_parser,
        image_placeholder_parser,
    ):
        skipped_name = _maybe_register(registry, module.make)
        if skipped_name:
            skipped.append(skipped_name)
    return registry, skipped


__all__ = ["ParserDependencyMissing", "build_extended_registry"]
