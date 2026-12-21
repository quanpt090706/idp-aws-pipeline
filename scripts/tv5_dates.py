"""Replay the same scanned invoice through five hints using the Lambda image offline."""

import csv
import json
import re
import sys
from pathlib import Path

from lambdas.parse.handler import workflow_result
from lambdas.vi_ocr.handler import normalize_invoice, ocr_text, read_invoice

root = Path(sys.argv[1])
writer = csv.writer(sys.stdout, lineterminator="\n")
writer.writerow(
    [
        "sample",
        "printed",
        "expected",
        "ocr_digits_match",
        "scenario",
        "hint",
        "parsed",
        "status",
        "date_warning",
    ]
)


def digits(text):
    return re.sub(r"\D", "", text)


for row in json.loads((root / "ground_truth.json").read_text())["samples"]:
    if row["quality"] != "scan":
        continue
    body = (root / row["image"]).read_bytes()
    raw, signals = read_invoice(body, "image/jpeg", "vi")
    printed = row["printed_fields"]["invoice_date"]
    expected = row["fields"]["invoice_date"]
    exact = digits(printed) in digits(" ".join(ocr_text(raw)))
    y, m, d = expected.split("-")
    truth = {y + m + d: "YMD", m + d + y: "MDY", d + m + y: "DMY"}[digits(printed)]
    for scenario in ["AUTO", "DMY", "MDY", "YMD", "MATCH"]:
        hint = truth if scenario == "MATCH" else scenario
        result = workflow_result(raw, normalize_invoice(raw, signals, "vi", hint))
        warnings = "|".join(
            w["code"] for w in result["warnings"] if w.get("field") == "invoice_date"
        )
        writer.writerow(
            [
                row["id"],
                printed,
                expected,
                exact,
                scenario,
                hint,
                result["extracted"].get("invoice_date"),
                result["status"],
                warnings,
            ]
        )
    sys.stdout.flush()
