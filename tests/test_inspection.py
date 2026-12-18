import pytest

from lambdas.parse.parsers.inspection import inspect_document, ocr_text, resolve_invoice_date


@pytest.mark.parametrize("lines,language,kind", [
    (["ĐƠN GIÁ", "TỔNG TIỀN"], "vi", "INVOICE"),
    (["Bảng điểm học kỳ"], "vi", "TRANSCRIPT"),
    (["Student ID", "Course Code"], "en", "TRANSCRIPT"),
    (["Invoice"], "en", "INVOICE"),
    (["Hóa đơn / Invoice"], "MIXED", "INVOICE"),
    (["Receipt", "Transcript"], "en", "MIXED"),
    (["Total", "123.00"], "UNKNOWN", "UNKNOWN"),
    ([], "UNKNOWN", "UNKNOWN"),
])
def test_inspect_ocr_lines(lines, language, kind):
    blocks = [{"BlockType": "LINE", "Text": line} for line in lines]
    result = inspect_document(ocr_text({"Blocks": blocks}))
    assert (result.language, result.document_type) == (language, kind)


def test_local_ocr_conflicts_and_uncertainty_require_review():
    raw = {"pages": [[{"text": "HÓA ĐƠN"}, {"text": "Hạn thanh toán 25/04/2025"}]]}
    result = inspect_document(ocr_text(raw))
    assert result.date_orders == {"DMY"}
    assert result.warnings("AUTO", "INVOICE") == []
    assert [w["code"] for w in result.warnings("en", "TRANSCRIPT")] == [
        "LANGUAGE_MISMATCH", "DOCUMENT_TYPE_MISMATCH",
    ]
    assert [w["code"] for w in inspect_document([]).warnings("vi", "INVOICE")] == [
        "LANGUAGE_UNCERTAIN", "DOCUMENT_TYPE_UNCERTAIN",
    ]


@pytest.mark.parametrize("raw,hint,context,expected,code", [
    ("03/04/2025", "DMY", "Hóa đơn", None, "AMBIGUOUS_DATE"),
    ("03/04/2025", "AUTO", "Due date 25/04/2025", "2025-04-03", None),
    ("03/04/2025", "MDY", "MM/DD/YYYY", "2025-03-04", None),
    ("03/04/2025", "DMY", "Due date 04/25/2025", None, "DATE_ORDER_MISMATCH"),
    ("03/04/2025", "AUTO", "DD/MM/YYYY MM/DD/YYYY", None, "DATE_ORDER_MISMATCH"),
    ("03/04/2025", "AUTO", "Ref 25/04/2025 Due date 31/02/2025", None, "AMBIGUOUS_DATE"),
    ("25/04/2025", "MDY", "", None, "DATE_ORDER_MISMATCH"),
    ("25/04/2025", "YMD", "", None, "DATE_ORDER_MISMATCH"),
    ("2025-04-25", "YMD", "", "2025-04-25", None),
    ("2025-04-25", "DMY", "", None, "DATE_ORDER_MISMATCH"),
    ("29/02/2025", "DMY", "", None, "INVALID_DATE"),
    ("04/04/2025", "MDY", "", "2025-04-04", None),
])
def test_cross_check_dates(raw, hint, context, expected, code):
    result, warning = resolve_invoice_date(raw, None, hint, inspect_document([context]).date_orders)
    assert result == expected
    if code:
        assert warning["code"] == code
        assert warning["raw_value"] == raw
        if code != "INVALID_DATE":
            assert warning["candidates"]
    elif raw == "03/04/2025":
        assert warning["code"] == "DATE_ORDER_RESOLVED"
        assert warning["severity"] == "INFO"
    else:
        assert warning is None
