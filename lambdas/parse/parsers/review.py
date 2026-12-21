"""Shared checks for OCR results and human-confirmed documents. No AWS dependencies."""

import re
import unicodedata
from datetime import date
from decimal import Decimal


def issue(code, field, message):
    return {"code": code, "field": field, "message": message}


def money_warnings(data):
    warnings = []
    subtotal, tax, total = (
        Decimal(str(data[k])) if data.get(k) is not None else None
        for k in ("subtotal", "tax_amount", "total_amount")
    )
    # Invoice-level reduction, in currency units. Line amounts are before this discount.
    discount = Decimal(str(data.get("discount_amount") or 0))
    items = data.get("items", [])
    for index, item in enumerate(items):
        if all(item.get(k) is not None for k in ("quantity", "unit_price", "amount")):
            expected = Decimal(str(item["quantity"])) * Decimal(str(item["unit_price"]))
            if expected != Decimal(str(item["amount"])):
                warnings.append(issue("LINE_ITEM_MISMATCH", f"items[{index}].amount",
                                      "Số lượng nhân đơn giá khác thành tiền."))
    item_sum = None
    if items and all(i.get("amount") is not None for i in items):
        item_sum = sum(Decimal(str(i["amount"])) for i in items)
    base = subtotal if subtotal is not None else item_sum
    if discount < 0 or (discount and (base is None or discount > base)):
        warnings.append(issue("INVALID_DISCOUNT", "discount_amount",
                              "Cần số tiền giảm từ 0 đến tạm tính và đủ dữ liệu để đối chiếu."))
    # Preserve the previous treatment of missing tax for invoices without a discount.
    if subtotal is not None and total is not None and (tax is not None or discount):
        if subtotal - discount + (tax or 0) != total:
            warnings.append(issue("TOTAL_MISMATCH", "total_amount",
                                  "Tạm tính trừ giảm giá cộng thuế khác tổng tiền."))
    expected = subtotal
    if expected is None and total is not None:
        expected = total - (tax or 0) + discount
    if item_sum is not None and expected is not None and item_sum != expected:
        warnings.append(issue("ITEM_SUM_MISMATCH", "items",
                              "Tổng các dòng khác số tiền trước giảm giá và thuế."))
    return warnings


# Fields ending in ? are optional. OCR confidence and status never come from the browser.
INVOICE = {
    "vendor_name": "text", "invoice_number": "text?", "invoice_date": "date",
    "currency": "currency", "subtotal": "number?", "discount_amount": "number?",
    "tax_amount": "number?", "total_amount": "number",
}
ITEM = {"description": "text", "quantity": "number?", "unit_price": "number?", "amount": "number"}
TRANSCRIPT = {
    "student_id": "text", "student_name": "text", "school_name": "text?",
    "academic_year": "text?", "gpa": "number?",
}
SUBJECT = {"code": "text", "name": "text", "credits": "number?", "score": "number", "letter_grade": "text?"}


def _valid(value, kind):
    if value is None:
        return kind.endswith("?")
    kind = kind.rstrip("?")
    if kind == "number":
        if type(value) not in (int, float) or not 0 <= value <= 9_007_199_254_740_991:
            return False
        return Decimal(str(value)).as_tuple().exponent >= -6
    if not isinstance(value, str) or not value or len(value) > 512:
        return False
    if kind == "currency":
        return bool(re.fullmatch("[A-Z]{3}", value))
    if kind == "date":
        try:
            return date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False
    return not any(unicodedata.category(c).startswith("C") for c in value)


def _validate_fields(values, schema, prefix="", collection=None):
    if not isinstance(values, dict) or values.keys() - schema.keys() - {collection}:
        return [issue("INVALID_INPUT", prefix.rstrip(".") or "document", "Dữ liệu có trường không hợp lệ.")]
    errors = []
    for key, kind in schema.items():
        value = values.get(key)
        if isinstance(value, str):
            value = values[key] = value.strip()
        if not _valid(value, kind):
            errors.append(issue("INVALID_FIELD", prefix + key, "Giá trị thiếu hoặc sai định dạng."))
    return errors


def validate_confirmation(document_type, data):
    if not isinstance(data, dict):
        return [issue("INVALID_INPUT", "document", "Thiếu dữ liệu xác nhận.")]
    if document_type == "INVOICE":
        schema, collection, row_schema = INVOICE, "items", ITEM
    elif document_type == "TRANSCRIPT":
        schema, collection, row_schema = TRANSCRIPT, "subjects", SUBJECT
    else:
        return [issue("INVALID_INPUT", "document_type", "Loại tài liệu không hợp lệ.")]
    errors = _validate_fields(data, schema, collection=collection)
    rows = data.get(collection, [])
    if not isinstance(rows, list) or (collection == "subjects" and not rows):
        return errors + [issue("INVALID_INPUT", collection, "Hãy kiểm tra các dòng dữ liệu.")]
    for index, row in enumerate(rows):
        errors.extend(_validate_fields(row, row_schema, f"{collection}[{index}]."))
    if not errors and document_type == "INVOICE":
        errors.extend(money_warnings(data))
    return errors
