"""Inspect embedded PDF text locally and identify pages that need OCR."""

from __future__ import annotations

import argparse
import json
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

import pymupdf


# Exclude pages whose only text is a page number or a short header.
MIN_ALPHANUMERIC_CHARACTERS = 20


@dataclass(frozen=True)
class PageText:
    page_number: int
    text: str
    ocr_reason: str | None


def extract_pdf_text(pdf_bytes: bytes) -> list[PageText]:
    """Extract text and mark OCR fallback per page. Raise on unreadable PDFs."""
    # Ask MuPDF for replacement characters when a glyph has no Unicode mapping.
    flags = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_USE_CID_FOR_UNKNOWN_UNICODE
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as document:
        if not document.is_pdf or document.needs_pass or document.page_count == 0:
            raise ValueError("Expected a readable, unlocked PDF with at least one page.")
        pages = []
        for page in document:
            text = page.get_text("text", sort=True, flags=flags).strip()
            pages.append(PageText(page.number + 1, text, _ocr_reason(text)))
        return pages


def _ocr_reason(text: str) -> str | None:
    if any(
        character == "\ufffd"
        or (unicodedata.category(character) in {"Cc", "Co"} and not character.isspace())
        for character in text
    ):
        return "suspect_encoding"
    if not text:
        return "no_text"
    if sum(character.isalnum() for character in text) < MIN_ALPHANUMERIC_CHARACTERS:
        return "sparse_text"
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    args = parser.parse_args()
    try:
        pages = extract_pdf_text(args.pdf.read_bytes())
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Could not read PDF: {error}\n")
    result = {
        "pages_requiring_ocr": [page.page_number for page in pages if page.ocr_reason],
        "pages": [asdict(page) for page in pages],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
