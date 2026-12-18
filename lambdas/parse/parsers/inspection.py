"""Cross-check upload hints against OCR text without using filenames or user IDs."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable

from .common import DateOrder, date_candidates, make_warning, normalize_label


# Headings are strong signals. Require two distinct ordinary labels otherwise.
KEYWORDS = {
    ("vi", "INVOICE"): (
        ("hoa don", "phieu thanh toan"),
        ("tong tien", "tong cong", "don gia", "thanh tien", "thue gtgt", "don vi ban", "ma so thue"),
    ),
    ("en", "INVOICE"): (
        ("invoice", "receipt"),
        ("amount due", "total", "subtotal", "unit price", "tax", "bill to", "payment terms"),
    ),
    ("vi", "TRANSCRIPT"): (
        ("bang diem", "ket qua hoc tap"),
        ("mssv", "ma sinh vien", "ten mon", "ma mon", "tin chi", "hoc ky", "nam hoc"),
    ),
    ("en", "TRANSCRIPT"): (
        ("transcript", "report card"),
        ("student id", "student name", "credits", "course code", "semester", "grade", "academic year"),
    ),
}


def _blocks_text(blocks):
    lines = [b.get("Text", "") for b in blocks if b.get("BlockType") == "LINE"]
    if lines:
        yield from lines
    else:
        yield " ".join(b.get("Text", "") for b in blocks if b.get("BlockType") == "WORD")


def ocr_text(raw: dict) -> Iterable[str]:
    """Accept Textract Expense/Document Analysis and the local VietOCR page format."""
    yield from _blocks_text(raw.get("Blocks", []))
    for expense in raw.get("ExpenseDocuments", []):
        yield from _blocks_text(expense.get("Blocks", []))
        for field in expense.get("SummaryFields", []):
            label = (field.get("LabelDetection") or {}).get("Text", "")
            value = (field.get("ValueDetection") or {}).get("Text", "")
            yield f"{label} {value}"
    for page in raw.get("pages", []):
        for line in page:
            yield line["text"]


def _classify(values: set[str]) -> str:
    if not values:
        return "UNKNOWN"
    return next(iter(values)) if len(values) == 1 else "MIXED"


@dataclass(frozen=True)
class Inspection:
    language: str
    document_type: str
    date_orders: frozenset[str]

    def warnings(self, language: str, document_type: str) -> list[dict]:
        warnings = []
        if self.language in ("UNKNOWN", "MIXED"):
            warnings.append(make_warning(
                "LANGUAGE_UNCERTAIN", "language", "Hãy xác nhận ngôn ngữ của tài liệu.",
                detected=self.language, requested=language,
            ))
        elif language not in ("AUTO", self.language):
            warnings.append(make_warning(
                "LANGUAGE_MISMATCH", "language", "Ngôn ngữ nhận diện khác lựa chọn khi tải lên.",
                detected=self.language, requested=language,
            ))
        if self.document_type != document_type:
            uncertain = self.document_type in ("UNKNOWN", "MIXED")
            warnings.append(make_warning(
                "DOCUMENT_TYPE_UNCERTAIN" if uncertain else "DOCUMENT_TYPE_MISMATCH",
                "document_type", "Hãy đối chiếu loại tài liệu với bản gốc.",
                detected=self.document_type, requested=document_type,
            ))
        return warnings


# Use other labelled dates and printed format instructions, never arbitrary numbers.
RELATED_DATE = re.compile(
    r"\b(?:due date|payment date|date due|han thanh toan|ngay den han|ngay thanh toan)"
    r"\s*[:.-]?\s*(\d{1,2}([./-])\d{1,2}\2\d{4})\b"
)
FORMAT = re.compile(r"\b(dd|mm|yyyy)([./-])(mm|dd)\2(yyyy|dd)\b")


def inspect_document(lines: Iterable[str]) -> Inspection:
    text = " ".join(lines).lower().replace("đ", "d")
    folded = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    words = f" {normalize_label(folded)} "
    languages = set()
    types = set()
    for (language, kind), (titles, labels) in KEYWORDS.items():
        if any(f" {title} " in words for title in titles) or sum(
            f" {label} " in words for label in labels
        ) >= 2:
            languages.add(language)
            types.add(kind)

    orders = set()
    for match in RELATED_DATE.finditer(folded):
        raw = match[1]
        if len(date_candidates(raw)) == 1:
            first, second, _ = raw.split(match[2])
            if int(first) > 12:
                orders.add("DMY")
            elif int(second) > 12:
                orders.add("MDY")
    for match in FORMAT.finditer(folded):
        order = (match[1][0] + match[3][0] + match[4][0]).upper()
        if order in ("DMY", "MDY", "YMD"):
            orders.add(order)
    return Inspection(_classify(languages), _classify(types), frozenset(orders))


def resolve_invoice_date(
    raw: str, verified: DateOrder | None, requested: str, evidence: frozenset[str]
) -> tuple[str | None, dict | None]:
    """Treat the upload selection as a hint, not a verified date order."""
    candidates = date_candidates(raw, date_order=verified)
    if verified and candidates:
        return candidates[0], None
    if not candidates:
        return None, make_warning("INVALID_DATE", "invoice_date", "Ngày hóa đơn không hợp lệ.", raw_value=raw)

    numeric = re.fullmatch(r"(\d{1,4})[./-]\d{1,2}[./-]\d{2,4}", raw.strip())
    if not numeric:
        return candidates[0], None
    if len(numeric[1]) == 4:
        possible = {"YMD": candidates[0]}
    else:
        possible = {}
        for order in ("DMY", "MDY"):
            matches = date_candidates(raw, date_order=order)
            if matches:
                possible[order] = matches[0]
    orders = evidence if requested == "AUTO" else evidence | {requested}
    if len(orders) > 1 or not orders.issubset(possible):
        return None, make_warning(
            "DATE_ORDER_MISMATCH", "invoice_date", "Thứ tự ngày mâu thuẫn với tài liệu.",
            raw_value=raw, candidates=candidates, requested=requested, evidence=sorted(evidence),
        )
    if len(candidates) == 1:
        return candidates[0], None
    if evidence:
        order = next(iter(evidence))
        return possible[order], make_warning(
            "DATE_ORDER_RESOLVED", "invoice_date", f"Đã xác định thứ tự {order} theo ngữ cảnh tài liệu.",
            raw_value=raw, severity="INFO",
        )
    return None, make_warning(
        "AMBIGUOUS_DATE", "invoice_date", "Cần xác nhận thứ tự ngày và tháng.",
        raw_value=raw, candidates=candidates, requested=requested,
    )
