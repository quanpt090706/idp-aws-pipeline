from __future__ import annotations

import unittest

import pymupdf

from lambdas.parse.pdf_text import PageText, _ocr_reason, extract_pdf_text


class PdfTextTest(unittest.TestCase):
    def test_mixed_pdf_flags_only_pages_that_need_ocr(self) -> None:
        text = "Invoice number 12345 and total amount 67890"
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((72, 72), text)
            scanned_image = page.get_pixmap()
            scan = document.new_page()
            scan.insert_image(scan.rect, pixmap=scanned_image)
            sparse = document.new_page()
            sparse.insert_text((72, 72), "Page 3")
            pdf_bytes = document.tobytes()

        self.assertEqual(
            extract_pdf_text(pdf_bytes),
            [
                PageText(1, text, None),
                PageText(2, "", "no_text"),
                PageText(3, "Page 3", "sparse_text"),
            ],
        )

    def test_suspect_unicode_triggers_ocr_even_when_text_is_long(self) -> None:
        for character in ("\ufffd", "\ue000", "\x01"):
            with self.subTest(character=character):
                self.assertEqual(
                    _ocr_reason(f"Hóa đơn và tổng số tiền thanh toán {character}"),
                    "suspect_encoding",
                )
