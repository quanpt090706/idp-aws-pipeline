"""Vietnamese invoice extraction from OCR pages with quadrilateral text boxes."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Iterable

from .inspection import resolve_invoice_date
from .common import (
    LOW_CONFIDENCE_THRESHOLD,
    DateOrder,
    average_confidence,
    date_candidates,
    detect_currency,
    make_warning,
    parse_number,
)
from .invoice import REQUIRED_FIELDS, check_invoice


def _fold(text: str) -> str:
    """Keep punctuation and offsets for slicing values from NFC Vietnamese text."""
    text = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    return "".join(c for c in text if not unicodedata.combining(c))


@dataclass(frozen=True)
class Cell:
    text: str
    x: float
    y: float
    height: float
    score: float | None


def _rows(page: list[dict[str, Any]]) -> Iterable[list[Cell]]:
    cells = []
    for line in page:
        text = unicodedata.normalize("NFC", " ".join(line["text"].split()))
        if not text:
            continue
        xs, ys = zip(*line["polygon"])
        height = max(ys) - min(ys)
        score = line.get("confidence")
        # Both local recognizers use a probability on [0, 1].
        score = 100 * score if score is not None and 0 <= score <= 1 else None
        cells.append(Cell(text, min(xs), min(ys) + height / 2, height, score))

    row = []
    for cell in sorted(cells, key=lambda c: (c.y, c.x)):
        if row and cell.y - row[0].y > 0.55 * min(row[0].height, cell.height):
            yield sorted(row, key=lambda c: c.x)
            row = []
        row.append(cell)
    if row:
        yield sorted(row, key=lambda c: c.x)


SELLER = re.compile(r"^(?:ten (?:don vi )?nguoi ban|(?:ten )?don vi ban(?: hang)?|nguoi ban(?: hang)?|nha cung cap)\b")
SELLER_METADATA = re.compile(r"^(?:ma so thue|mst|dia chi|(?:so )?dien thoai|so tai khoan|fax|e-?mail)\b")
BUSINESS = re.compile(r"^(?:cong ty|doanh nghiep|cua hang|ho kinh doanh|dai ly|trung tam|sieu thi|nha hang|nha sach)\b")
NUMBER = re.compile(
    r"^(?:so hoa don|so hd|ma hoa don|so(?=\s*(?::|\(no\.?\))))"
    r"\s*(?:\((?:invoice (?:no\.?|number)|no\.?)\))?\s*[:#]?\s*([a-z0-9./-]*\d[a-z0-9./-]*)$"
)
HEADER_ID = re.compile(r"[A-Z]{2,10}[-.][A-Z0-9]*\d[A-Z0-9]*")
DATE = re.compile(r"^ngay(?: lap(?: hoa don)?| hoa don| phat hanh| ban)?\s*:?\s*(?=(?:ngay )?\d)")
MONEY_LABEL = re.compile(
    r"^(?P<subtotal>cong tien hang|tong tien hang|tam tinh|tong tien truoc thue)"
    r"|^(?P<tax_amount>(?:tien )?(?:thue(?: gtgt)?|vat)(?:\s*\d+(?:[.,]\d+)?\s*%)?)"
    r"|^(?P<total_amount>tong cong(?: tien)? thanh toan|tong tien thanh toan|tong thanh toan"
    r"|so tien phai (?:tra|thanh toan)|thanh tien thanh toan|tong tien sau thue"
    r"|tong cong|tong tien|cong)"
)
UNIT = re.compile(r"^\s*\((VN[ĐD]|USD|EUR|đồng|đ|₫|\$|€)\)", re.I)
CURRENCY = re.compile(r"VN[ĐD]|USD|EUR|đồng|đ|₫|\$|€", re.I)
AMOUNT = re.compile(r"-?\d+(?:[., ]\d{3})*(?:[.,]\d{1,2})?")
BILINGUAL_MONEY = {
    "subtotal": re.compile(r"^\((?:sub\s?total|total before tax|total amount before tax)\)", re.I),
    "tax_amount": re.compile(r"^\((?:vat|vat amount|tax amount)\)", re.I),
    "total_amount": re.compile(r"^\((?:total payment|total amount|total amount payable|amount due)\)", re.I),
}


def _amount(text: str) -> tuple[int | float | None, str | None]:
    """Require one numeric value. Never join arbitrary OCR digits across letters."""
    text = text.strip()
    token = CURRENCY.match(text)
    if token:
        text = text[token.end():].strip()
    else:
        token = next((m for m in CURRENCY.finditer(text) if m.end() == len(text)), None)
        if token:
            text = text[:token.start()].strip()
    currency = (detect_currency(token.group()) or "VND") if token else None
    if not token and re.fullmatch(r"[-0-9., ]+ [a-zA-Z]", text):
        # A damaged currency glyph must not become part of the amount.
        text = text[:-2].rstrip()
    if not AMOUNT.fullmatch(text):
        return None, currency
    if re.fullmatch(r"-?\d+(?:[., ]\d{3})+", text):
        return int(re.sub(r"[., ]", "", text)), currency
    return parse_number(text), currency


def _money_field(row: list[Cell], text: str, label: str) -> tuple[str, str, bool] | None:
    match = MONEY_LABEL.match(label)
    if match:
        raw = text[match.end():].lstrip(" :=")
        translation = BILINGUAL_MONEY[match.lastgroup].match(raw)
        if translation:
            raw = raw[translation.end():].lstrip(" :=")
        unit = UNIT.match(raw)
        if unit:
            raw = unit[1] + " " + raw[unit.end():].lstrip(" :=")
        if not raw or re.match(r"[-\d$€₫]", raw) or CURRENCY.match(raw):
            return match.lastgroup, raw, False

    # A fuzzy label is useful only with an independent amount cell and review.
    if len(row) == 2 and _amount(row[1].text)[0] is not None:
        left = _fold(row[0].text).rstrip(":")
        aliases = {
            "subtotal": ("cong tien hang", "tong tien hang"),
            "tax_amount": ("thue gtgt", "tien thue gtgt"),
            "total_amount": ("tong cong thanh toan", "thanh tien thanh toan", "so tien phai tra"),
        }
        left = re.sub(r"\s*\d+(?:[.,]\d+)?%$", "", left)
        for key, labels in aliases.items():
            if any(SequenceMatcher(None, left, alias).ratio() >= 0.85 for alias in labels):
                return key, row[1].text, True
    return None


def _item(row: list[Cell], with_price: bool) -> dict[str, Any] | None:
    if len(row) != (4 if with_price else 3):
        return None
    quantity, _ = _amount(row[1].text)
    price = _amount(row[2].text)[0] if with_price else None
    amount, _ = _amount(row[-1].text)
    if quantity is None or amount is None or (with_price and price is None):
        return None
    return {
        "description": row[0].text, "quantity": quantity, "unit_price": price, "amount": amount,
        "confidence": average_confidence(cell.score for cell in row),
    }


def _seller(rows: list[list[Cell]], index: int) -> tuple[str, float | None] | None:
    row = rows[index]
    first = row[0]
    label = _fold(first.text)
    seller = SELLER.match(label)
    if seller:
        def seller_value(text: str) -> str:
            return re.sub(r"^\(seller(?: name)?\)\s*[:\-]?\s*", "", text, flags=re.I).lstrip(" :-")

        value = seller_value(first.text[seller.end():].lstrip(" :-"))
        if value:
            return value, first.score
        for cell in row[1:]:
            value = seller_value(cell.text)
            if value and not SELLER_METADATA.match(_fold(value)):
                return value, cell.score

    business = BUSINESS.match(label) if index < 5 else None
    if business and business.end() < len(first.text):
        return first.text, first.score
    if (seller or business) and index + 1 < len(rows):
        below = rows[index + 1][0]
        below_label = _fold(below.text)
        if (abs(below.x - first.x) < first.height and below.y - first.y < 3 * first.height
                and ":" not in below.text and not below_label.startswith(("hoa don", "ngay", "khach hang"))
                and not SELLER_METADATA.match(below_label)):
            return below.text, below.score
    return None


def parse_invoice_vi(
    document: dict[str, Any],
    *,
    date_order: DateOrder | None = None,
    requested_date_order: str = "AUTO",
    date_evidence: frozenset[str] = frozenset(),
    handwritten: bool = False,
) -> dict[str, Any]:
    """Parse one invoice, keeping upload hints separate from a verified date order."""
    fields: dict[str, Any] = dict.fromkeys((*REQUIRED_FIELDS, "invoice_number", "currency", "subtotal", "tax_amount"))
    fields["items"] = []
    warnings: list[dict[str, Any]] = []
    scores: dict[str, float | None] = {}
    conflicts: set[str] = set()

    def record(field: str, value: Any, score: float | None) -> None:
        if value is None or field in conflicts:
            return
        if fields[field] is not None and fields[field] != value:
            conflicts.add(field)
            warnings.append(make_warning("CONFLICTING_VALUES", field, "Multiple values detected.",
                                         candidates=[fields[field], value]))
            fields[field] = None
            scores.pop(field, None)
            return
        fields[field] = value
        scores[field] = score

    def read_date(raw: str, score: float | None, *, require_complete: bool = False) -> bool:
        cleaned = _fold(raw)
        if re.search(r"\bthang\b", cleaned) and not cleaned.startswith("ngay "):
            raw = "Ngày " + raw
            cleaned = "ngay " + cleaned
        cleaned = re.sub(r"(\d)[.,](?=\s+(?:thang|nam))", r"\1", cleaned)
        if require_complete and not date_candidates(cleaned):
            return False
        value, warning = resolve_invoice_date(cleaned, date_order, requested_date_order, date_evidence)
        if warning:
            warnings.append({**warning, "raw_value": raw})
        if value is not None:
            record("invoice_date", value, score)
        return True

    for page_index, page in enumerate(document["pages"]):
        rows = list(_rows(page))
        table = False
        buyer_section = False
        for index, row in enumerate(rows):
            text = " ".join(cell.text for cell in row)
            label = _fold(text)
            score = None if any(c.score is None for c in row) else min(c.score for c in row)
            if re.search(r"\b(?:sl|so luong)\b", label) and "thanh tien" in label:
                table = not handwritten
                with_price = "don gia" in label
                continue
            money = _money_field(row, text, label)
            if money:
                table = False
                key, raw, approximate = money
                if approximate:
                    warnings.append(make_warning("UNCERTAIN_LABEL", key, "Check OCR label.", raw_value=text))
                amount, currency = _amount(raw)
                if amount is None:
                    warnings.append(make_warning("INVALID_FIELD_VALUE", key, "Check the printed amount.", raw_value=raw))
                record(key, amount, score)
                record("currency", currency, score)
                continue
            if table:
                item = _item(row, with_price)
                if item:
                    fields["items"].append(item)
                    if score is None or score < LOW_CONFIDENCE_THRESHOLD:
                        warnings.append(make_warning(
                            "MISSING_CONFIDENCE" if score is None else "LOW_CONFIDENCE",
                            f"items[{len(fields['items']) - 1}]", "Hãy kiểm tra dòng hàng.", confidence=score,
                        ))
                    continue
                if not any(w["code"] == "INCOMPLETE_LINE_ITEM" for w in warnings):
                    warnings.append(make_warning("INCOMPLETE_LINE_ITEM", "items", "Check table layout and values."))
                table = len(row) >= 3
            has_cell_date = False
            for cell in row:
                date = DATE.match(_fold(cell.text))
                if date and read_date(cell.text[date.end():], cell.score, require_complete=len(row) > 1):
                    has_cell_date = True
            if not has_cell_date and (date := DATE.match(label)):
                read_date(text[date.end():], score)
            if label.startswith(("don vi tien te", "tien te", "loai tien")):
                record("currency", detect_currency(text) or ("VND" if label.endswith(" dong") else None), score)
            if label.startswith(("khach hang", "nguoi mua", "don vi mua", "ho ten nguoi mua", "ho va ten khach")):
                buyer_section = True
            if page_index == 0 and (not buyer_section or SELLER.match(label)):
                seller = _seller(rows, index)
                if seller:
                    record("vendor_name", *seller)
            number = NUMBER.fullmatch(label)
            if number:
                record("invoice_number", text[number.start(1):], score)
                continue
            for cell in row:
                match = NUMBER.fullmatch(_fold(cell.text))
                if match:
                    record("invoice_number", cell.text[match.start(1):], cell.score)
                elif index < 5 and HEADER_ID.fullmatch(cell.text):
                    record("invoice_number", cell.text, cell.score)

    if handwritten:
        warnings.append(make_warning("HANDWRITTEN_DOCUMENT", "document", "Verify handwritten fields."))
    check_invoice(fields, scores, warnings)
    return {
        "document_type": "INVOICE",
        "extracted": fields,
        "warnings": warnings,
        "confidence": average_confidence(scores.get(key) for key in REQUIRED_FIELDS),
    }
