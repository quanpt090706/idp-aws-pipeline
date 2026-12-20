from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from lambdas.parse import handler, parse_invoice
from lambdas.parse.parsers.common import parse_date, parse_number


FIXTURES = Path(__file__).parent / "fixtures"


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


class InvoiceParserTest(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = load_json(FIXTURES / "textract" / "invoice.json")

    def test_parses_complete_invoice_fixture(self) -> None:
        expected = load_json(FIXTURES / "expected" / "invoice.json")

        self.assertEqual(parse_invoice(self.raw), expected)

    def test_textract_hyphenated_day_and_pounds_keep_total_validation(self) -> None:
        for total, currency in (("£225.00", {}), ("225.00", {"Currency": {"Code": "GBP"}})):
            with self.subTest(total=total):
                fields = [
                    ("VENDOR_NAME", "Acme Inc."),
                    ("INVOICE_RECEIPT_ID", "ENV10"),
                    ("INVOICE_RECEIPT_DATE", "08-Mar-2013"),
                    ("SUBTOTAL", "200.00"),
                    ("TAX", "20.00"),
                ]
                raw = {"ExpenseDocuments": [{"SummaryFields": [
                    {"Type": {"Text": kind}, "ValueDetection": {"Text": value, "Confidence": 99}}
                    for kind, value in fields
                ] + [{"Type": {"Text": "TOTAL"},
                      "ValueDetection": {"Text": total, "Confidence": 99}, **currency}]}]}

                result = parse_invoice(raw)
                self.assertEqual(result["extracted"]["invoice_date"], "2013-03-08")
                self.assertEqual(result["extracted"]["currency"], "GBP")
                self.assertEqual(result["extracted"]["total_amount"], 225)
                self.assertEqual(result["extracted"]["invoice_number"], "ENV10")
                self.assertEqual(result["extracted"]["vendor_name"], "Acme Inc.")
                self.assertEqual([warning["code"] for warning in result["warnings"]], ["TOTAL_MISMATCH"])

    def test_vendor_wins_over_higher_confidence_receiver(self) -> None:
        raw = load_json(FIXTURES / "textract" / "invoice_seller_and_receiver.json")

        result = parse_invoice(raw)

        self.assertEqual(result["extracted"]["vendor_name"], "Demo Seller")
        self.assertEqual(result["warnings"], [])

    def test_invoice_total_takes_priority_over_outstanding_balance(self) -> None:
        fields = self.raw["ExpenseDocuments"][0]["SummaryFields"]
        total = next(field for field in fields if field["Type"]["Text"] == "TOTAL")
        balance = {"Type": {"Text": "AMOUNT_DUE"}, "ValueDetection": {"Text": "250 VND", "Confidence": 100}}
        expected_total = parse_number(total["ValueDetection"]["Text"])
        for position in (0, len(fields)):
            with self.subTest(position=position):
                fields.insert(position, balance)
                result = parse_invoice(self.raw)
                fields.pop(position)
                self.assertEqual(result["extracted"]["total_amount"], expected_total)
                self.assertEqual(result["warnings"], [])

        fields.remove(total)
        fields.append(balance)
        self.assertEqual(parse_invoice(self.raw)["extracted"]["total_amount"], 250)

    def test_receiver_only_leaves_vendor_missing_and_requires_review(self) -> None:
        raw = load_json(FIXTURES / "textract" / "invoice_seller_and_receiver.json")
        document = raw["ExpenseDocuments"][0]
        document["SummaryFields"] = [
            field for field in document["SummaryFields"] if field["Type"]["Text"] != "VENDOR_NAME"
        ]
        receiver = document["SummaryFields"][0]

        for field_type, label in (("RECEIVER_NAME", "Bill To"), ("RECEIVER_ADDRESS", "Vendor")):
            with self.subTest(field_type=field_type):
                receiver["Type"]["Text"] = field_type
                receiver["LabelDetection"]["Text"] = label

                result = parse_invoice(raw)
                warning_pairs = [(warning["code"], warning["field"]) for warning in result["warnings"]]

                self.assertIsNone(result["extracted"]["vendor_name"])
                self.assertEqual(warning_pairs, [("MISSING_REQUIRED_FIELD", "vendor_name")])
                self.assertEqual(handler._result_status(result), "NEEDS_REVIEW")

    def test_discarded_line_item_warnings_use_collection_path(self) -> None:
        items = self.raw["ExpenseDocuments"][0]["LineItemGroups"][0]["LineItems"]
        items.insert(0, {"LineItemExpenseFields": [
            {"Type": {"Text": "PRICE"}, "ValueDetection": {"Text": "unreadable", "Confidence": 95.0}},
        ]})

        result = parse_invoice(self.raw)

        self.assertEqual([item["description"] for item in result["extracted"]["items"]], ["Sua tuoi", "Banh demo"])
        warning_details = {
            (warning["code"], warning["field"], warning.get("source_row"))
            for warning in result["warnings"]
        }
        self.assertEqual(warning_details, {
            ("EMPTY_LINE_ITEM", "items", 1),
            ("INVALID_LINE_ITEM_VALUE", "items", 1),
        })

    def test_missing_and_low_confidence_fields_create_warnings(self) -> None:
        raw = copy.deepcopy(self.raw)
        fields = raw["ExpenseDocuments"][0]["SummaryFields"]
        raw["ExpenseDocuments"][0]["SummaryFields"] = [
            field
            for field in fields
            if field["Type"]["Text"] != "INVOICE_RECEIPT_DATE"
        ]
        vendor = next(field for field in fields if field["Type"]["Text"] == "VENDOR_NAME")
        vendor["ValueDetection"]["Confidence"] = 55.0

        result = parse_invoice(raw)
        warning_pairs = {(warning["code"], warning["field"]) for warning in result["warnings"]}

        self.assertIsNone(result["extracted"]["invoice_date"])
        self.assertIn(("MISSING_REQUIRED_FIELD", "invoice_date"), warning_pairs)
        self.assertIn(("LOW_CONFIDENCE", "vendor_name"), warning_pairs)

    def test_number_normalization_supports_common_locales(self) -> None:
        cases = {
            "450.000 VND": 450000,
            "15,400,000": 15400000,
            "$1,234.56": 1234.56,
            "1.234,56 EUR": 1234.56,
            "8,5": 8.5,
        }

        for raw_value, expected in cases.items():
            with self.subTest(raw_value=raw_value):
                self.assertEqual(parse_number(raw_value), expected)

    def test_date_normalization(self) -> None:
        cases = {
            "2025-12-31": "2025-12-31",
            "2025/12/31": "2025-12-31",
            "12/31/2025": "2025-12-31",
            "31.12.2025": "2025-12-31",
            "31/12/25": "2025-12-31",
            "December 31, 2025": "2025-12-31",
            "31 Dec. 2025": "2025-12-31",
            "Ngày 05 tháng 04 năm 2025": "2025-04-05",
            "02/29/2024": "2024-02-29",
            "02/29/2025": None,
            "31/04/2025": None,
            "03/04/2025": None,
            "03/03/2025": "2025-03-03",
        }
        for raw_value, expected in cases.items():
            with self.subTest(raw_value=raw_value):
                self.assertEqual(parse_date(raw_value), expected)

    def test_invoice_date_uses_explicit_date_order(self) -> None:
        fields = self.raw["ExpenseDocuments"][0]["SummaryFields"]
        date_field = next(
            field for field in fields if field["Type"]["Text"] == "INVOICE_RECEIPT_DATE"
        )
        date_field["ValueDetection"]["Text"] = "03/04/2025"
        for order, expected in (("MDY", "2025-03-04"), ("DMY", "2025-04-03")):
            with self.subTest(order=order):
                result = parse_invoice(self.raw, date_order=order)
                self.assertEqual(result["extracted"]["invoice_date"], expected)
                self.assertEqual(result["warnings"], [])


if __name__ == "__main__":
    unittest.main()
