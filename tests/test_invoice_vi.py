import pytest

from lambdas.parse import parse_invoice_vi
from lambdas.parse.handler import _result_status


def page(*rows):
    # Shuffle boxes so extraction must use coordinates instead of source order.
    boxes = []
    for y, row in enumerate(rows):
        for x, text in enumerate(row):
            left, top = 100 * x, y * 20 + x
            boxes.append({
                "text": text,
                "polygon": [[left, top], [left + 85, top], [left + 85, top + 12], [left, top + 12]],
                "confidence": 0.95,
            })
    return boxes[::-1]


def test_invoice_vi_extracts_rows_and_checks_contract():
    raw = {"pages": [page(
        ("Đơn vị bán hàng:", "Công ty Ánh Mai"),
        ("Số hóa đơn:", "HD-336"),
        ("Ngày lập:", "03/04/2025"),
        ("Khách hàng: Công ty Việt",),
        ("Tên hàng", "SL", "Đơn giá", "Thành tiền"),
        ("Bút chì", "2", "930.000", "1 860 000"),
        ("Cộng tiền hàng", "1.860,000"),
        ("Thuế GTGT 10%", "186 000"),
        ("Tổng cộng thanh toán", "2.046 000 đ"),
    )]}
    result = parse_invoice_vi(raw, date_order="DMY")
    assert _result_status(result) == "SUCCEEDED"
    assert result["confidence"] == 95
    assert result["extracted"] == {
        "invoice_date": "2025-04-03", "invoice_number": "HD-336", "vendor_name": "Công ty Ánh Mai",
        "total_amount": 2046000, "currency": "VND", "subtotal": 1860000, "tax_amount": 186000,
        "items": [{"quantity": 2, "description": "Bút chì", "amount": 1860000,
                   "unit_price": 930000, "confidence": 95}],
    }
    assert parse_invoice_vi(raw, date_order="MDY")["extracted"]["invoice_date"] == "2025-03-04"
    result = parse_invoice_vi(raw)
    assert _result_status(result) == "NEEDS_REVIEW"
    assert result["extracted"]["invoice_date"] is None
    assert result["warnings"][0]["code"] == "AMBIGUOUS_DATE"
    assert result["warnings"][0]["raw_value"] == "03/04/2025"


def test_invoice_vi_multiline_vendor_and_inline_values():
    raw = {"pages": [page(
        ("HỘ KINH DOANH", "HÓA ĐƠN BÁN LẺ"),
        ("Nguyễn Thị Hồng",),
        ("Ngày 01. tháng 11. năm 2026",),
    ), page(("Tổng tiền: 1324.000₫",))]}
    result = parse_invoice_vi(raw)
    assert result["warnings"] == []
    assert result["extracted"]["vendor_name"] == "Nguyễn Thị Hồng"
    assert result["extracted"]["total_amount"] == 1324000
    assert result["extracted"]["invoice_date"] == "2026-11-01"
    assert _result_status(parse_invoice_vi(raw, handwritten=True)) == "NEEDS_REVIEW"


@pytest.mark.parametrize("seller_row", [
    ("Đơn vị bán hàng (Seller):", "Công ty Ví dụ"),
    ("Đơn vị bán hàng", "(Seller):", "Công ty Ví dụ"),
    ("Đơn vị bán hàng (Company name):", "Công ty Ví dụ"),
])
def test_invoice_vi_reads_bilingual_labels(seller_row):
    raw = {"pages": [page(
        seller_row,
        ("Số (No.):", "00000790"),
        ("Ngày lập: 28/05/2025",),
        ("Người mua (Buyer):", "Công ty Bên Mua"),
        ("Tổng cộng tiền thanh toán (Total payment):", "2.166.480 VND"),
    )]}

    result = parse_invoice_vi(raw)
    fields = result["extracted"]
    assert fields["vendor_name"] == "Công ty Ví dụ"
    assert fields["invoice_number"] == "00000790"
    assert fields["invoice_date"] == "2025-05-28"
    assert fields["total_amount"] == 2166480
    assert fields["currency"] == "VND"
    assert result["warnings"] == []


@pytest.mark.parametrize("metadata", [
    "Mã số thuế 0123456789", "Ma so thue 0123456789", "MST 0123456789",
    "Địa chỉ 12 Lê Lợi", "Dia chi 12 Le Loi", "Điện thoại 0123456789",
    "Dien thoai 0123456789", "Số tài khoản 0123456789", "So tai khoan 0123456789",
    "Fax 0123456789", "Email sales@example.com",
])
def test_invoice_vi_does_not_use_seller_metadata_as_name(metadata):
    raw = {"pages": [page(
        ("Đơn vị bán hàng:",), (metadata,),
        ("Ngày lập: 31/12/2025",), ("Tổng tiền: 100.000 VND",),
    )]}
    result = parse_invoice_vi(raw)
    assert result["extracted"]["vendor_name"] is None
    assert [(w["code"], w["field"]) for w in result["warnings"]] == [
        ("MISSING_REQUIRED_FIELD", "vendor_name"),
    ]
    assert _result_status(result) == "NEEDS_REVIEW"


@pytest.mark.parametrize("date_and_number", [
    ("Ngày lập: 31/12/2025", "Số hóa đơn: HD-001"),
    ("Số hóa đơn: HD-001", "Ngày lập: 31/12/2025"),
])
def test_invoice_vi_reads_date_and_number_from_same_row(date_and_number):
    raw = {"pages": [page(
        ("Đơn vị bán hàng: Công ty Ánh Mai",), date_and_number,
        ("Tổng tiền: 100.000 VND",),
    )]}
    result = parse_invoice_vi(raw)
    assert result["extracted"]["invoice_date"] == "2025-12-31"
    assert result["extracted"]["invoice_number"] == "HD-001"
    assert result["warnings"] == []
    assert _result_status(result) == "SUCCEEDED"


@pytest.mark.parametrize("seller_row", [
    ("Đơn vị bán hàng:", "MST:", "0101234567"),
    ("Đơn vị bán hàng: Địa chỉ 12 Lê Lợi",),
    ("Đơn vị bán hàng:", "Tax code", "0101234567"),
    ("Đơn vị bán hàng:", "Địa chỉ 12 Lê Lợi"),
    ("Đơn vị bán hàng:",),
])
def test_invoice_vi_does_not_read_metadata_or_invoice_number_as_seller(seller_row):
    result = parse_invoice_vi({"pages": [page(
        seller_row, ("Số hóa đơn 00000790",),
        ("Ngày lập: 28/05/2025",), ("Tổng tiền: 100.000 VND",),
    )]})
    assert result["extracted"]["vendor_name"] is None
    assert result["extracted"]["invoice_number"] == "00000790"
    assert _result_status(result) == "NEEDS_REVIEW"


@pytest.mark.parametrize("number_row", [
    ("Ký hiệu", "AA-25E", "Số (No.):", "00000790"),
    ("Ký hiệu: AA-25E  Số (No.): 00000790",),
    ("Ký hiệu", "AA-25E", "Số", "(No.):", "00000790"),
])
def test_invoice_vi_prefers_explicit_invoice_number_over_serial_and_generic_number(number_row):
    result = parse_invoice_vi({"pages": [page(
        ("Đơn vị bán hàng: Công ty Ví dụ",), ("Số : 12",),
        number_row, ("Số: 99",), ("Ngày lập: 28/05/2025",),
        ("Tổng tiền: 100.000 VND",),
    )]})
    assert result["extracted"]["invoice_number"] == "00000790"
    assert _result_status(result) == "SUCCEEDED"


def test_invoice_vi_requires_review_when_explicit_number_has_no_value():
    result = parse_invoice_vi({"pages": [page(
        ("Đơn vị bán hàng: Công ty Ví dụ",), ("Số: 99",),
        ("Ký hiệu", "AA-25E", "Số (No.):"), ("Ngày lập: 28/05/2025",),
        ("Tổng tiền: 100.000 VND",),
    )]})
    assert result["extracted"]["invoice_number"] is None
    assert [(w["code"], w["field"]) for w in result["warnings"]] == [
        ("MISSING_REQUIRED_FIELD", "invoice_number"),
    ]
    assert _result_status(result) == "NEEDS_REVIEW"


@pytest.mark.parametrize("total_label", ["Tổng cộng (Total)", "Tổng cộng (Grand total)", "(Grand total)"])
def test_invoice_vi_reads_bilingual_totals_and_ignores_signature(total_label):
    result = parse_invoice_vi({"pages": [page(
        ("Đơn vị bán hàng: Công ty Ví dụ",), ("Ngày lập: 28/05/2025",),
        ("Cộng tiền hàng (Sub-total)", "2.000.000"),
        ("Thuế GTGT (VAT): 166.480",), (total_label, "2.166.480 VND"),
        ("Người bán hàng (Seller):", "Ký tên"),
        ("Người bán hàng (Seller):", "Nguyễn Văn Mẫu"),
    )]})
    fields = result["extracted"]
    assert fields["vendor_name"] == "Công ty Ví dụ"
    assert fields["subtotal"] == 2000000
    assert fields["total_amount"] == 2166480
    assert _result_status(result) == "SUCCEEDED"


def test_invoice_vi_rejects_wrong_totals_and_uncertain_currency():
    raw = {"pages": [page(
        ("Cửa hàng Hoa",), ("Ngày lập: 31/12/2025",),
        ("Tạm tính: 5.000",), ("Thuế GTGT 10%: 500",), ("Tổng tiền", "55.000 g"),
    )]}
    result = parse_invoice_vi(raw)
    assert result["extracted"]["currency"] is None
    assert {w["code"] for w in result["warnings"]} == {"MISSING_REQUIRED_FIELD", "TOTAL_MISMATCH"}
    assert _result_status(result) == "NEEDS_REVIEW"


def test_invoice_vi_does_not_guess_buyer_or_join_unrelated_digits():
    raw = {"pages": [page(
        ("Người mua hàng:",), ("Công ty của khách",), ("Ngày thanh toán: 20/05/2025",),
        ("Tổng cộng", "078-000"), ("Tổng tiền bằng chữ: một triệu đồng",),
    )]}
    result = parse_invoice_vi(raw)
    for key in ("vendor_name", "invoice_date", "total_amount"):
        assert result["extracted"][key] is None
    assert _result_status(result) == "NEEDS_REVIEW"


def test_invoice_vi_conflicting_amounts_and_missing_scores():
    raw = {"pages": [page(("Đại lý ABC",), ("Ngày 31/01/2026",), ("Tổng tiền", "1.000 VND")),
                     page(("Tổng tiền", "5.000 USD"))]}
    raw["pages"][0][-1].pop("confidence")
    result = parse_invoice_vi(raw)
    assert result["extracted"]["total_amount"] is None
    assert result["extracted"]["currency"] is None
    assert {w["code"] for w in result["warnings"]} == {"CONFLICTING_VALUES", "MISSING_CONFIDENCE"}
    assert _result_status(result) == "NEEDS_REVIEW"


def test_low_score_and_mismatched_items_trigger_review():
    raw = {"pages": [page(
        ("Công ty Sen",), ("Ngày lập: 2025-01-05",),
        ("Mặt hàng", "SL", "Đơn giá", "Thành tiền"),
        ("Cà phê", "2", "10.000", "12.000"),
        ("Tổng thanh toán", "20 000 đồng"),
    )]}
    raw["pages"][0][-1]["confidence"] = 0.6
    result = parse_invoice_vi(raw)
    assert {w["code"] for w in result["warnings"]} == {
        "LOW_CONFIDENCE", "LINE_ITEM_MISMATCH", "ITEM_SUM_MISMATCH"
    }
    assert _result_status(result) == "NEEDS_REVIEW"


def test_empty_ocr_is_reviewed():
    result = parse_invoice_vi({"pages": [[]]})
    assert result["confidence"] == 0
    assert result["extracted"]["items"] == []
    assert _result_status(result) == "NEEDS_REVIEW"


def test_invoice_vi_currency_in_label_and_labeled_long_date():
    raw = {"pages": [page(
        ("Nhà cung cấp: An Phú",),
        ("Ngày lập: Ngày 5 tháng 4 năm 2025",),
        ("Tổng cộng tiền thanh toán (VNĐ):", "3.688,000"),
    )]}
    result = parse_invoice_vi(raw)
    assert result["extracted"]["currency"] == "VND"
    assert result["extracted"]["total_amount"] == 3688000
    assert result["extracted"]["invoice_date"] == "2025-04-05"
    assert not result["warnings"]
