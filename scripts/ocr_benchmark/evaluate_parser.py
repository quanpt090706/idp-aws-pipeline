"""Evaluate the Vietnamese parser on saved OCR, without feeding it reference values."""

from collections import Counter
from pathlib import Path
import argparse
import json
import sys
import unicodedata

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lambdas.parse import parse_invoice_vi
from lambdas.parse.parsers.inspection import inspect_document, ocr_text, resolve_invoice_date

ROOT = Path("tests/samples/ocr/benchmark_vi")
OUTPUT = ROOT / "parser"
PRIMARY = ("vendor_name", "invoice_date", "total_amount", "currency")


def normalized(value):
    if isinstance(value, str):
        return unicodedata.normalize("NFC", " ".join(value.split())).casefold()
    return value


def score_run(run, manifest):
    from lambdas.parse.handler import _result_status

    samples = {sample["id"]: sample for sample in manifest["samples"]}
    if len(samples) != len(manifest["samples"]):
        raise ValueError("Manifest contains duplicate sample ids")
    if "samples" in run:
        documents = run["samples"]
    else:
        documents = {doc["id"]: doc for doc in run["documents"]}
        if len(documents) != len(run["documents"]):
            raise ValueError("Run contains duplicate sample ids")
    if not documents:
        raise ValueError("Run contains no OCR samples")
    unknown = [key for key in documents if key not in samples]
    if unknown:
        raise ValueError("Run ids missing from manifest: " + ", ".join(unknown))

    groups = {"standard": [], "expected_review": []}
    for key, doc in documents.items():
        sample = samples[key]
        raw = {"pages": doc["pages"]}
        signals = inspect_document(ocr_text(raw))
        handwritten = sample.get("handwritten", False)
        pdf_text = doc.get("route") == "PDF_TEXT"
        auto = parse_invoice_vi(raw, requested_date_order="AUTO", date_evidence=signals.date_orders,
                                handwritten=handwritten)
        auto["warnings"].extend(signals.warnings("AUTO", "INVOICE"))
        known = parse_invoice_vi(raw, date_order="DMY", handwritten=handwritten)
        fields = sample["fields"]
        printed = sample.get("printed_fields", fields)
        scored = [field for field in PRIMARY[:3] if field in printed and fields.get(field) is not None]
        row = {"id": key, "auto_review": pdf_text or _result_status(auto) == "NEEDS_REVIEW"}
        for mode, result in (("AUTO", auto), ("Known DMY", known)):
            checks = {field: normalized(result["extracted"][field]) == normalized(fields[field])
                      for field in scored}
            if len(scored) == 3:
                checks["joint"] = all(checks.values())
            row[mode] = checks

        # Use reference text to identify expected date review independently of OCR errors.
        expected_review = sample.get("expected_review", False) or handwritten or pdf_text
        printed_date = sample.get("printed_fields", {}).get("invoice_date")
        if isinstance(printed_date, str):
            evidence = inspect_document(sample.get("reference_lines", [])).date_orders
            _, warning = resolve_invoice_date(printed_date, None, "AUTO", evidence)
            expected_review = expected_review or (warning is not None and warning.get("severity") != "INFO")
        groups["expected_review" if expected_review else "standard"].append(row)
    return groups


def format_scores(groups):
    report = []
    for group, label in (("standard", "Standard cases"), ("expected_review", "Expected review cases")):
        rows = groups[group]
        review_ids = [row["id"] for row in rows if row["auto_review"]]
        report.extend([
            f"## {label} ({len(rows)})",
            "",
            "| Field | AUTO exact | Known DMY exact |",
            "|---|---:|---:|",
        ])
        for field in (*PRIMARY[:3], "joint"):
            totals = []
            for mode in ("AUTO", "Known DMY"):
                matches = [row[mode][field] for row in rows if field in row[mode]]
                totals.append(f"{sum(matches)}/{len(matches)}")
            name = "Joint exact match" if field == "joint" else field
            report.append(f"| {name} | {totals[0]} | {totals[1]} |")
        report.extend(["", f"AUTO needs review {len(review_ids)}/{len(rows)}"])
        if group == "expected_review":
            for row in rows:
                status = "NEEDS_REVIEW" if row["auto_review"] else "SUCCEEDED"
                report.append(f"- {row['id']} — {status}")
        report.append("")
    return "\n".join(report)


def legacy_report():
    data = json.loads((OUTPUT / "transformer-prep.json").read_text(encoding="utf-8"))
    documents = {doc["id"]: doc for doc in data["documents"]}
    counts = Counter()
    hits = Counter()
    results = []
    manual = []
    for file in ("ground_truth.json", "real_ground_truth.json", "hard_case.json"):
        samples = json.loads((ROOT / file).read_text(encoding="utf-8"))["samples"]
        handwritten = file != "ground_truth.json"
        for sample in samples:
            doc = documents.pop(sample["id"])
            raw = {"pages": doc["pages"]}
            result = parse_invoice_vi(raw, date_order="DMY", handwritten=handwritten)
            if handwritten:
                manual.append({"id": doc["id"], **result})
                continue
            extracted = result["extracted"]
            checks = {
                key: normalized(extracted[key]) == normalized(sample["fields"][key])
                for key in sample["printed_fields"]
            }
            counts.update(checks.keys())
            hits.update(checks)
            checks["three"] = all(checks[key] for key in PRIMARY[:3])
            checks["four"] = all(checks[key] for key in PRIMARY)
            ambiguous = any(w["code"] == "AMBIGUOUS_DATE" for w in parse_invoice_vi(raw)["warnings"])
            results.append({"id": doc["id"], "matches": checks, "ambiguous_without_order": ambiguous, **result})

    if documents:
        raise ValueError(f"Unexpected OCR inputs: {list(documents)}")
    for key in ("three", "four"):
        counts[key] = len(results)
        hits[key] = sum(r["matches"][key] for r in results)
    missing_review = [r["id"] for r in results if not r["matches"]["four"] and not r["warnings"]]
    report = [
        "# P0.5 — Trích xuất hóa đơn tiếng Việt",
        "",
        "Chấm giá trị trả về theo đúng trường, với thứ tự ngày DMY đã biết của bộ sinh mẫu. "
        "So sánh chuỗi sau chuẩn hóa Unicode, khoảng trắng và hoa thường, giữ nguyên dấu. "
        "Mẫu dùng để phát triển parser, chưa phải tập kiểm thử độc lập.",
        "",
        "| Trường | Khớp | Tỷ lệ |", "|---|---:|---:|",
    ]
    labels = {"three": "Tên, ngày, tổng tiền", "four": "Cả ba và tiền tệ"}
    for key, n in counts.items():
        report.append(f"| {labels.get(key, key)} | {hits[key]}/{n} | {hits[key] / n:.1%} |")
    report.extend([
        "",
        f"- Có cảnh báo trên {sum(bool(r['warnings']) for r in results)}/{len(results)} mẫu in.",
        f"- Số mẫu sai hoặc thiếu trường ưu tiên nhưng không có cảnh báo là {len(missing_review)}.",
        f"- Khi bỏ DMY, có {sum(r['ambiguous_without_order'] for r in results)} ngày mơ hồ cần xác nhận.",
        "- Tổng trước thuế và thuế chỉ chấm khi in trên hóa đơn. Chưa chấm từng dòng sản phẩm.",
        "",
        "## Các mẫu cần đối chiếu",
        "",
    ])
    for row in results:
        errors = [key for key, ok in row["matches"].items() if not ok and key not in labels]
        if errors:
            report.append(f"- {row['id']} — {', '.join(errors)}")
    report.extend([
        "",
        "## Chữ viết tay",
        "",
        "Đánh dấu thủ công bằng cờ handwritten. Các mẫu này được chuyển sang kiểm tra riêng. "
        "F2_04 chưa có đáp án số tiền được xác nhận.",
        "",
    ])
    for row in manual:
        report.append(f"- {row['id']} — " + ", ".join(dict.fromkeys(w["code"] for w in row["warnings"])))
    report.append("")
    (OUTPUT / "report.md").write_text("\n".join(report), encoding="utf-8")
    (OUTPUT / "parsed.json").write_text(
        json.dumps({"printed": results, "handwritten": manual}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print("\n".join(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    if args.run is None and args.manifest is None:
        legacy_report()
        return
    if args.run is None or args.manifest is None:
        parser.error("--run and --manifest must be supplied together")
    try:
        run = json.loads(args.run.read_text(encoding="utf-8"))
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        print(format_scores(score_run(run, manifest)))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
