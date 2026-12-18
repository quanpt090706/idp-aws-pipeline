"""Evaluate the Vietnamese parser on saved OCR, without feeding it reference values."""

from collections import Counter
from pathlib import Path
import json
import unicodedata

from lambdas.parse import parse_invoice_vi

ROOT = Path("tests/samples/ocr/benchmark_vi")
OUTPUT = ROOT / "parser"
PRIMARY = ("vendor_name", "invoice_date", "total_amount", "currency")


def normalized(value):
    if isinstance(value, str):
        return unicodedata.normalize("NFC", " ".join(value.split())).casefold()
    return value


def main():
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


if __name__ == "__main__":
    main()
