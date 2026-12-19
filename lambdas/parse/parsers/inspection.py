"""Cross-check upload hints against OCR text without using filenames or user IDs."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable

from .common import DateOrder, date_candidates, make_warning, normalize_label


# Match full heading lines. Require two distinct ordinary labels otherwise.
KEYWORDS = {
    ("vi", "INVOICE"): (
        r"hoa don(?: gia tri gia tang| gtgt| vat| ban le| ban hang| dien tu)*|phieu thanh toan",
        ("tong tien", "tong cong", "don gia", "thanh tien", "thue gtgt", "don vi ban", "ma so thue"),
    ),
    ("en", "INVOICE"): (
        r"(?:(?:tax|vat|sales|commercial|pro forma) )?invoice(?: vat)?|(?:sales |payment )?receipt",
        ("amount due", "total", "subtotal", "unit price", "tax", "bill to", "payment terms"),
    ),
    ("vi", "TRANSCRIPT"): (
        r"(?:bang diem|ket qua hoc tap)"
        r"(?: hoc ky(?: [0-9]+| i{1,3})?| hk ?(?:[0-9]+|i{1,3})| tich luy| toan khoa)?",
        ("mssv", "ma sinh vien", "ten mon", "ma mon", "tin chi", "hoc ky", "nam hoc"),
    ),
    ("en", "TRANSCRIPT"): (
        r"(?:academic |official |unofficial )*transcript(?: of records)?|report card",
        ("student id", "student name", "credits", "course code", "semester", "grade", "academic year"),
    ),
}

ENGLISH_HEADING_TAIL = (
    r"(?:\s*[:–—-]\s*|\s+|(?=#))"
    r"(?:(?:no\b\.?\s*[:#]?|#)\s*[a-z0-9]+(?:[./_-][a-z0-9]+)*"
    r"|(?=[a-z0-9./_-]*\d)[a-z0-9]+(?:[./_-][a-z0-9]+)*(?:\s*[/–—-]\s*\d+)?"
    r"|(?:fall|spring|summer|winter|semester|term)(?:\s+\d+(?:\s*[/–—-]\s*\d+)?)*)"
)

HEADING_TAILS = {
    ("vi", "INVOICE"): (
        r"(?:\s*[:–—-]\s*|\s+)(?:so|ky hieu)(?:\s*:\s*|\s+)"
        r"(?=[a-z0-9./_-]*[0-9])[a-z0-9]+(?:[./_-][a-z0-9]+)*"
    ),
    ("vi", "TRANSCRIPT"): (
        r"(?:\s*[:–—-]\s*|\s+)(?:nam hoc(?:\s*:\s*|\s+))?"
        r"[0-9]{4}\s*[/–—-]\s*[0-9]{4}"
    ),
    ("en", "INVOICE"): ENGLISH_HEADING_TAIL,
    ("en", "TRANSCRIPT"): ENGLISH_HEADING_TAIL,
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
            if label.strip():  # giá trị không có nhãn (VENDOR_NAME...) không phải tiêu đề tài liệu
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


def _heading_matches(heading: str) -> set[tuple[str, str]]:
    label = "" if re.search(r"[:/|]", heading) else normalize_label(heading)
    heading_text = " ".join(heading.split())
    return {
        key for key, (pattern, _) in KEYWORDS.items()
        if re.fullmatch(pattern, label)
        or re.fullmatch(rf"(?:{pattern}){HEADING_TAILS[key]}", heading_text)
    }


def inspect_document(lines: Iterable[str]) -> Inspection:
    text = "\n".join(lines).lower().replace("đ", "d")
    folded = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    headings = set()
    for line in folded.splitlines():
        line = line.strip().removesuffix(":")
        trailing = re.search(r"\s*\(([^()]*)\)\s*$", line)
        # "Hóa đơn số 1 (Invoice No. A1)": phần trong ngoặc là tiêu đề trọn vẹn thì tính kèm,
        # nhưng chỉ khi phần trước ngoặc cũng là tiêu đề (tránh "Xem chi tiết (invoice)").
        extra = _heading_matches(trailing[1].strip().removesuffix(":")) if trailing else set()
        heading = (line[:trailing.start()] if trailing else line).strip().removesuffix(":")
        # Try complete headings before splitting slashes inside IDs and dates.
        candidates = [[heading]]
        candidates.extend(
            [heading[:separator.start()], heading[separator.end():]]
            for separator in re.finditer(r"[/|]", heading)
        )
        if len(candidates) > 2:
            candidates.append(re.split(r"[/|]", heading))
        for parts in candidates:
            matches = [_heading_matches(part) for part in parts]
            if all(matches):
                headings.update(key for match in matches for key in match)
                headings.update(extra)
                break

    folded = " ".join(folded.splitlines())
    words = f" {normalize_label(folded)} "
    languages = set()
    types = set()
    for (language, kind), (_, labels) in KEYWORDS.items():
        if (language, kind) in headings or sum(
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
