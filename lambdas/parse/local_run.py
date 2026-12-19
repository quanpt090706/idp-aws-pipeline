"""Run a document parser against local OCR JSON without AWS credentials."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .parsers import parse_invoice, parse_invoice_vi, parse_transcript
from .parsers.inspection import inspect_document, ocr_text


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document_type", choices=("invoice", "invoice-vi", "transcript"))
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--language", choices=("AUTO", "vi", "en"), default="AUTO")
    order = parser.add_mutually_exclusive_group()
    order.add_argument("--date-order", choices=("DMY", "MDY"), help="Verified order for benchmarks.")
    order.add_argument("--requested-date-order", choices=("AUTO", "DMY", "MDY", "YMD"), default="AUTO")
    parser.add_argument("--handwritten", action="store_true")
    parser.add_argument("--id", help="Document ID in a Vietnamese OCR comparison file.")
    args = parser.parse_args()
    raw = json.loads(args.fixture.read_text(encoding="utf-8"))
    if args.document_type == "invoice-vi":
        if args.id:
            matches = [d for d in raw.get("documents", []) if d["id"] == args.id]
            if len(matches) != 1:
                parser.error("Expected exactly one matching document.")
            raw = matches[0]
        if "pages" not in raw:
            parser.error("Supply a single OCR document or select one with --id.")
    elif args.id or args.handwritten:
        parser.error("--id and --handwritten require invoice-vi.")

    inspection = inspect_document(ocr_text(raw))
    date_options = {
        "date_order": args.date_order,
        "requested_date_order": args.requested_date_order,
        "date_evidence": inspection.date_orders,
    }
    if args.document_type == "invoice-vi":
        result = parse_invoice_vi(raw, handwritten=args.handwritten, **date_options)
    elif args.document_type == "invoice":
        result = parse_invoice(raw, **date_options)
    else:
        result = parse_transcript(raw)
    result["warnings"].extend(inspection.warnings(args.language, result["document_type"]))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
