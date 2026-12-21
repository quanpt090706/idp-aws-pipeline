"""Contract shared by the parser and the confirmation Lambda."""

import pytest

from lambdas.parse.parsers.review import money_warnings, validate_confirmation


def invoice(**changes):
    return {
        "vendor_name": "Demo", "currency": "VND", "invoice_date": "2026-12-21",
        "subtotal": 100000, "discount_amount": 10000, "tax_amount": 0,
        "total_amount": 90000, "items": [{"description": "A", "amount": 100000}],
        **changes,
    }


@pytest.mark.parametrize("changes", [
    {}, {"tax_amount": None}, {"subtotal": None}, {"items": []},
    {"tax_amount": 9000, "total_amount": 99000},
    {"discount_amount": 100000, "total_amount": 0},
    {"discount_amount": None, "total_amount": 100000},
    {"discount_amount": 0, "total_amount": 100000},
    {"subtotal": 0.3, "discount_amount": 0.1, "total_amount": 0.2, "items": []},
])
def test_discount_balances_before_and_after_confirmation(changes):
    data = invoice(**changes)
    assert money_warnings(data) == []
    assert validate_confirmation("INVOICE", data) == []


@pytest.mark.parametrize("changes,code", [
    ({"total_amount": 100000}, "TOTAL_MISMATCH"),
    ({"subtotal": None, "total_amount": 100000}, "ITEM_SUM_MISMATCH"),
    ({"subtotal": None, "items": []}, "INVALID_DISCOUNT"),
    ({"discount_amount": 100001}, "INVALID_DISCOUNT"),
    ({"discount_amount": -1}, "INVALID_FIELD"),
    ({"discount_amount": "10000"}, "INVALID_FIELD"),
    ({"discount_amount": True}, "INVALID_FIELD"),
    ({"discount_amount": 0.0000001}, "INVALID_FIELD"),
    ({"items": [{"description": "A", "amount": 90000}]}, "ITEM_SUM_MISMATCH"),
])
def test_discount_rejects_invalid_or_unbalanced_confirmation(changes, code):
    assert code in {e["code"] for e in validate_confirmation("INVOICE", invoice(**changes))}


def test_missing_discount_does_not_excuse_wrong_total():
    data = invoice()
    del data["discount_amount"]
    assert money_warnings(data)[0]["code"] == "TOTAL_MISMATCH"
    data["total_amount"] = 100000
    assert validate_confirmation("INVOICE", data) == []
