from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from lambdas.parse import parse_invoice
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
