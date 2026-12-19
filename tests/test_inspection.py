import pymupdf
import pytest

from lambdas.parse.parsers.inspection import inspect_document, ocr_text, resolve_invoice_date
from lambdas.parse.pdf_text import extract_pdf_text
from lambdas.vi_ocr.handler import read_invoice


@pytest.mark.parametrize("lines,language,kind", [
    (["ĐƠN GIÁ", "TỔNG TIỀN"], "vi", "INVOICE"),
    (["Bảng điểm học kỳ"], "vi", "TRANSCRIPT"),
    (["Student ID", "Course Code"], "en", "TRANSCRIPT"),
    (["Invoice"], "en", "INVOICE"),
    (["Invoice No. A123"], "en", "INVOICE"),
    (["Invoice No. 12/2026"], "en", "INVOICE"),
    (["INVOICE #2026-001"], "en", "INVOICE"),
    (["Tax Invoice"], "en", "INVOICE"),
    (["Commercial Invoice"], "en", "INVOICE"),
    (["Invoice 2026-001"], "en", "INVOICE"),
    (["Invoice: INV-2026/001"], "en", "INVOICE"),
    (["Invoice - 18/12/2026"], "en", "INVOICE"),
    (["Official Transcript: Fall 2026"], "en", "TRANSCRIPT"),
    (["Academic Transcript - Semester 1 2025/2026"], "en", "TRANSCRIPT"),
    (["Unofficial Transcript Spring 2026"], "en", "TRANSCRIPT"),
    (["TRANSCRIPT OF RECORDS"], "en", "TRANSCRIPT"),
    (["Invoice", "HOA DON Trading Ltd"], "en", "INVOICE"),
    (["Đơn vị bán hàng: Công ty Hóa Đơn Việt"], "UNKNOWN", "UNKNOWN"),
    (["Người mua: Bảng Điểm Co"], "UNKNOWN", "UNKNOWN"),
    (["Vendor: HOA DON"], "UNKNOWN", "UNKNOWN"),
    (["Vendor: HOA DON Trading Ltd"], "UNKNOWN", "UNKNOWN"),
    (["Bill To: Invoice Services Ltd"], "UNKNOWN", "UNKNOWN"),
    (["Vendor: Invoice No. A123"], "UNKNOWN", "UNKNOWN"),
    (["Vendor: Hóa đơn / Invoice No. A123"], "UNKNOWN", "UNKNOWN"),
    (["Vendor: Hóa đơn số 000123 / Invoice No. A123"], "UNKNOWN", "UNKNOWN"),
    (["Bill To: Hóa đơn/Invoice No. 12/2026"], "UNKNOWN", "UNKNOWN"),
    (["Student name: Bảng điểm / Academic Transcript: Fall 2026"], "UNKNOWN", "UNKNOWN"),
    (["Hóa đơn số 000123 của Công ty Việt"], "UNKNOWN", "UNKNOWN"),
    (["HOA DON VAT"], "vi", "INVOICE"),
    (["Hóa đơn số 000123"], "vi", "INVOICE"),
    (["HÓA ĐƠN GTGT Số: 0001234"], "vi", "INVOICE"),
    (["Hóa đơn giá trị gia tăng - Ký hiệu 1C26TAA"], "vi", "INVOICE"),
    (["Bảng điểm học kỳ 1 năm học 2025-2026"], "vi", "TRANSCRIPT"),
    (["BẢNG ĐIỂM HK2 2025/2026"], "vi", "TRANSCRIPT"),
    (["HÓA ĐƠN GIÁ TRỊ GIA TĂNG (BẢN THỂ HIỆN CỦA HÓA ĐƠN ĐIỆN TỬ)",
      "Đơn vị bán hàng: Công ty TNHH Hóa Đơn Việt"], "vi", "INVOICE"),
    (["Hóa đơn / Invoice"], "MIXED", "INVOICE"),
    (["Hóa đơn / Invoice No. A123"], "MIXED", "INVOICE"),
    (["Hóa đơn số 000123 / Invoice No. A123"], "MIXED", "INVOICE"),
    (["HÓA ĐƠN GTGT Số: 0001234 / VAT Invoice No. 12/2026"], "MIXED", "INVOICE"),
    (["Hóa đơn giá trị gia tăng - Ký hiệu 1C26TAA | Invoice No. A123"], "MIXED", "INVOICE"),
    (["HÓA ĐƠN GTGT / VAT INVOICE #2026-001"], "MIXED", "INVOICE"),
    (["Bảng điểm / Academic Transcript: Fall 2026"], "MIXED", "TRANSCRIPT"),
    (["Bảng điểm học kỳ 1 năm học 2025-2026 / Academic Transcript: Fall 2026"], "MIXED", "TRANSCRIPT"),
    (["BẢNG ĐIỂM HK2 2025/2026 / Academic Transcript - Semester 2 2025/2026"], "MIXED", "TRANSCRIPT"),
    (["Hóa đơn/Invoice No. 12/2026"], "MIXED", "INVOICE"),
    (["Invoice No. A12/B34/Hóa đơn"], "MIXED", "INVOICE"),
    (["Bảng điểm/Academic Transcript - Semester 1 2025/2026"], "MIXED", "TRANSCRIPT"),
    (["Hóa đơn số 000123 (Invoice No. A123)"], "MIXED", "INVOICE"),
    (["Bảng điểm học kỳ 1 (Academic Transcript)"], "MIXED", "TRANSCRIPT"),
    (["Xem chi tiết (Invoice)"], "UNKNOWN", "UNKNOWN"),
    (["Sales Invoice (Original):"], "en", "INVOICE"),
    (["Invoice No. A123 :"], "en", "INVOICE"),
    (["Receipt", "Transcript"], "en", "MIXED"),
    (["Total", "123.00"], "UNKNOWN", "UNKNOWN"),
    ([], "UNKNOWN", "UNKNOWN"),
])
def test_inspect_ocr_lines(lines, language, kind):
    blocks = [{"BlockType": "LINE", "Text": line} for line in lines]
    result = inspect_document(ocr_text({"Blocks": blocks}))
    assert (result.language, result.document_type) == (language, kind)


def test_unlabeled_expense_value_is_not_a_heading():
    raw = {"ExpenseDocuments": [{
        "Blocks": [{"BlockType": "LINE", "Text": "Invoice"}],
        "SummaryFields": [
            {"Type": {"Text": "VENDOR_NAME"}, "ValueDetection": {"Text": "Hóa đơn số 000123"}},
            {"LabelDetection": {"Text": "Total"}, "ValueDetection": {"Text": "$100"}},
        ],
    }]}
    result = inspect_document(ocr_text(raw))
    assert (result.language, result.document_type) == ("en", "INVOICE")


def test_english_pdf_with_vietnamese_words_in_vendor_value():
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 72), "Invoice\nVendor: HOA DON Trading Ltd\nTotal: $100")
        pdf = document.tobytes()

    assert inspect_document(page.text for page in extract_pdf_text(pdf)).language == "en"
    assert read_invoice(pdf, "application/pdf", "AUTO") is None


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
