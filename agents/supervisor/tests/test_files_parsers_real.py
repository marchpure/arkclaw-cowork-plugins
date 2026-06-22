from __future__ import annotations

import asyncio
import importlib
import io
import unittest

from test_support import install_test_stubs

install_test_stubs()

from files import ParserDependencyMissing, build_extended_registry  # noqa: E402


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _have(library: str) -> bool:
    try:
        importlib.import_module(library)
        return True
    except ImportError:
        return False


HAVE_PYPDF = _have("pypdf")
HAVE_DOCX = _have("docx")
HAVE_PPTX = _have("pptx")
HAVE_OPENPYXL = _have("openpyxl")
HAVE_PYTESS = _have("pytesseract") and _have("PIL.Image")


class ExtendedRegistryTests(unittest.TestCase):
    def test_extended_registry_skips_missing_libs_gracefully(self):
        registry, skipped = build_extended_registry()
        names = {p.__class__.__name__ for p in registry.parsers}
        # Text/markdown is always present
        self.assertIn("PlainTextParser", names)
        self.assertIn("MarkdownParser", names)
        # Skipped list is non-empty iff some optional libs are missing
        expected_optional_count = sum(
            0 if available else 1 for available in (HAVE_PYPDF, HAVE_DOCX, HAVE_PPTX, HAVE_OPENPYXL, HAVE_PYTESS)
        )
        self.assertEqual(expected_optional_count, len(skipped))


@unittest.skipUnless(HAVE_PYPDF, "pypdf not installed")
class PdfParserTests(unittest.TestCase):
    def _build_two_page_pdf(self) -> bytes:
        # Build a deterministic two-page PDF using pypdf's writer.
        from pypdf import PdfWriter

        writer = PdfWriter()
        writer.add_blank_page(width=72 * 8.5, height=72 * 11)
        writer.add_blank_page(width=72 * 8.5, height=72 * 11)
        buf = io.BytesIO()
        writer.write(buf)
        return buf.getvalue()

    def test_pdf_parser_produces_one_page_per_pdf_page(self):
        from files.parsers.pdf_parser import make as make_parser

        parser = make_parser()
        doc = _run(
            parser.parse(
                mime_type="application/pdf",
                idriver_path="",
                raw_bytes=self._build_two_page_pdf(),
            )
        )
        self.assertEqual(2, len(doc.pages))
        self.assertEqual([1, 2], [p.page for p in doc.pages])

    def test_pdf_parser_supports_only_pdf(self):
        from files.parsers.pdf_parser import make as make_parser

        parser = make_parser()
        self.assertTrue(parser.supports("application/pdf"))
        self.assertFalse(parser.supports("text/plain"))


@unittest.skipUnless(HAVE_DOCX, "python-docx not installed")
class DocxParserTests(unittest.TestCase):
    def _build_docx(self) -> bytes:
        import docx

        document = docx.Document()
        document.add_paragraph("Hello from a docx file.")
        document.add_paragraph("Second paragraph with facts.")
        table = document.add_table(rows=2, cols=2)
        table.rows[0].cells[0].text = "Header A"
        table.rows[0].cells[1].text = "Header B"
        table.rows[1].cells[0].text = "1"
        table.rows[1].cells[1].text = "2"
        buf = io.BytesIO()
        document.save(buf)
        return buf.getvalue()

    def test_docx_parser_returns_text_and_table(self):
        from files.parsers.docx_parser import make as make_parser

        parser = make_parser()
        doc = _run(
            parser.parse(
                mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                idriver_path="",
                raw_bytes=self._build_docx(),
            )
        )
        self.assertEqual(1, len(doc.pages))
        self.assertIn("Hello from a docx", doc.pages[0].text)
        self.assertEqual(1, len(doc.pages[0].tables))
        self.assertIn("Header A", doc.pages[0].tables[0].rendered_text)


@unittest.skipUnless(HAVE_PPTX, "python-pptx not installed")
class PptxParserTests(unittest.TestCase):
    def _build_pptx(self) -> bytes:
        from pptx import Presentation

        pres = Presentation()
        for index, body in enumerate(["Slide one body", "Slide two body"], start=1):
            slide_layout = pres.slide_layouts[5]  # title only
            slide = pres.slides.add_slide(slide_layout)
            slide.shapes.title.text = f"Title {index}"
            # add a text box body via placeholders if available; simplest is title only
        buf = io.BytesIO()
        pres.save(buf)
        return buf.getvalue()

    def test_pptx_parser_emits_one_page_per_slide(self):
        from files.parsers.pptx_parser import make as make_parser

        parser = make_parser()
        doc = _run(
            parser.parse(
                mime_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                idriver_path="",
                raw_bytes=self._build_pptx(),
            )
        )
        self.assertEqual(2, len(doc.pages))
        self.assertIn("Title 1", doc.pages[0].text)
        self.assertIn("Title 2", doc.pages[1].text)


@unittest.skipUnless(HAVE_OPENPYXL, "openpyxl not installed")
class XlsxParserTests(unittest.TestCase):
    def _build_xlsx(self) -> bytes:
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Numbers"
        ws.append(["Item", "Qty"])
        ws.append(["Apples", 3])
        ws.append(["Pears", 5])
        ws2 = wb.create_sheet(title="Empty")
        ws2.append(["", ""])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def test_xlsx_parser_one_page_per_sheet_and_carries_table(self):
        from files.parsers.xlsx_parser import make as make_parser

        parser = make_parser()
        doc = _run(
            parser.parse(
                mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                idriver_path="",
                raw_bytes=self._build_xlsx(),
            )
        )
        self.assertEqual(2, len(doc.pages))
        numbers_page = doc.pages[0]
        self.assertEqual(1, len(numbers_page.tables))
        self.assertIn("Apples", numbers_page.tables[0].rendered_text)
        self.assertEqual("Numbers!A1:B3", numbers_page.tables[0].cell_range)


class MissingDependencyShimTests(unittest.TestCase):
    def test_dependency_missing_carries_library_name(self):
        try:
            raise ParserDependencyMissing("xyz_parser", "nonexistent_lib")
        except ParserDependencyMissing as exc:
            self.assertEqual("xyz_parser", exc.parser_name)
            self.assertEqual("nonexistent_lib", exc.library)
            self.assertIn("install 'nonexistent_lib'", exc.message)


if __name__ == "__main__":
    unittest.main()
