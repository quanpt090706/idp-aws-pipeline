"""Verify OCR comparison runs and summarize counts or before/after timings."""
import argparse
import hashlib
import json
from pathlib import Path
from statistics import median

ROOT = Path("tests/samples/ocr/benchmark_vi")
OUT = ROOT / "comparison"
NAMES = {"paddle": "PP-OCRv5 Latin", "seq2seq": "VietOCR Seq2Seq",
         "transformer": "VietOCR Transformer", "tesseract": "Tesseract vie"}
FIELDS = ["vendor_name", "invoice_date", "total_amount", "currency", "invoice_number"]


def compare_runs(before, after):
    old, new = before["samples"], after["samples"]
    if not old and not new:
        raise ValueError("Both runs have an empty sample list")
    missing_after = [key for key in old if key not in new]
    missing_before = [key for key in new if key not in old]
    missing_sha = [f"{label}/{key}" for label, rows in (("before", old), ("after", new))
                   for key, row in rows.items() if not row.get("input_sha256")]
    changed = [key for key in old if key in new and old[key].get("input_sha256")
               and new[key].get("input_sha256") and old[key]["input_sha256"] != new[key]["input_sha256"]]
    errors = []
    if missing_after:
        errors.append("missing from after: " + ", ".join(missing_after))
    if missing_before:
        errors.append("missing from before: " + ", ".join(missing_before))
    if missing_sha:
        errors.append("missing input SHA-256: " + ", ".join(missing_sha))
    if changed:
        errors.append("changed input SHA-256: " + ", ".join(changed))
    if not missing_before and not missing_after and list(old) != list(new):
        errors.append(f"sample order differs: before {list(old)}, after {list(new)}")
    if errors:
        raise ValueError("Incompatible runs: " + "; ".join(errors))

    def timings(row):
        first = row["first_call"]
        cold = first.get("total_ms")
        if cold is None:
            cold = first["import_ms"] + first["model_load_ms"] + first["recognition_ms"]
        return cold, median(row["warm_ms"]) if row["warm_ms"] else None

    def format_times(before_ms, after_ms):
        before_text = f"{before_ms:.2f}" if before_ms is not None else "n/a"
        after_text = f"{after_ms:.2f}" if after_ms is not None else "n/a"
        if before_ms is None or after_ms is None:
            return f"{before_text} | {after_text} | n/a | n/a"
        delta = after_ms - before_ms
        percent = f"{delta / before_ms:+.2%}" if before_ms else "n/a"
        return f"{before_text} | {after_text} | {delta:+.2f} | {percent}"

    table = [
        f"Before build {before.get('build_id', 'unknown')} → after build {after.get('build_id', 'unknown')}",
        "| Sample | Cold before (ms) | Cold after (ms) | Cold Δ (ms) | Cold Δ (%) | "
        "Warm before (ms) | Warm after (ms) | Warm Δ (ms) | Warm Δ (%) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    cold_before, cold_after, warm_before, warm_after = [], [], [], []
    for key in old:
        old_cold, old_warm = timings(old[key])
        new_cold, new_warm = timings(new[key])
        cold_before.append(old_cold)
        cold_after.append(new_cold)
        if old_warm is not None and new_warm is not None:
            warm_before.append(old_warm)
            warm_after.append(new_warm)
        table.append(f"| {key} | {format_times(old_cold, new_cold)} | {format_times(old_warm, new_warm)} |")
    cold = format_times(median(cold_before), median(cold_after))
    warm = format_times(median(warm_before), median(warm_after)) if warm_before else format_times(None, None)
    table.append(f"| Median | {cold} | {warm} |")
    return "\n".join(table)


def legacy_report():
    if __package__:
        from .benchmark import read_json, score_sample, summarize
    else:
        from benchmark import read_json, score_sample, summarize

    refs = [ROOT / name for name in ("ground_truth.json", "real_ground_truth.json", "hard_case.json")]
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in refs}
    samples = [sample for p in refs for sample in read_json(p)["samples"]]
    review = read_json(OUT / "review.json")
    for sample in read_json(refs[1])["samples"]:
        amounts = review[sample["id"]]
        assert sum(amounts["line_amounts"]) == amounts["total"] == sample["fields"]["total_amount"]

    table = [
        "# So sánh OCR tiếng Việt trên CPU",
        "",
        "48 hóa đơn in giả lập gồm 16 ảnh sạch, 16 scan giả lập và 16 ảnh suy giảm chất lượng. "
        "Mỗi ô trường là số trang tìm thấy giá trị in nguyên vẹn trong văn bản OCR, có chuẩn hóa "
        "Unicode, hoa thường và khoảng trắng. Parser ghép nhãn với giá trị thuộc P0.5.",
        "",
        "| Engine | Xử lý | Tên | Ngày | Tổng tiền | Tiền tệ | Số HĐ | Khớp cả 3¹ | CER | WER | p50 (s) | p95 (s) | RSS (MiB) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    handwriting = [
        "## Mẫu thật", "",
        "Tên người bán được in sẵn. Tổng tiền viết tay đã đối chiếu bằng cách cộng 12 dòng trên từng phiếu. "
        "Ngày viết vào ô rời nên không chấm theo chuỗi. F2_04 được tách riêng, chỉ chấm tiêu đề in.",
        "",
        "| Engine | Xử lý | Tên đúng /2 | Tổng F2_03 (603.250) | Tổng F2_05 (478.000) | Tiêu đề F2_04 |",
        "|---|---|---:|---|---|---|",
    ]
    for engine, label in NAMES.items():
        for variant, mode in (("raw", "Gốc"), ("prep", "Có")):
            name = f"{engine}-{variant}"
            data = read_json(OUT / f"{name}.json")
            assert data["engine"] == name and data["references"] == hashes
            for sample, row in zip(samples, data["documents"], strict=True):
                assert row["id"] == sample["id"] and row["inference_seconds"] > 0
                assert all(row[k] == v for k, v in score_sample(sample, row["pages"]).items())
            synthetic = [r for r in data["documents"] if r["quality"] in ("scan", "degraded", "clean")]
            stats = summarize(synthetic)
            assert stats == data["summary"]["synthetic"] and len(synthetic) == 48
            fields = " | ".join(str(stats["field_value_recall"][k]["found"]) for k in FIELDS)
            joint = sum(all(row["fields_found"][key] for key in FIELDS[:3]) for row in synthetic)
            timing = stats["inference_seconds"]
            mem = f"{data['peak_rss_mib']:.0f}"
            if engine == "tesseract":
                mem += f" / {data['child_peak_mib']:.0f}"
            prefix = f"| [{label}]({name}.json) | {mode} |"
            table.append(
                f"{prefix} {fields} | {joint} | {stats['character_error_rate']:.2%} | "
                f"{stats['word_error_rate']:.2%} | {timing['p50']:.2f} | {timing['p95']:.2f} | {mem} |"
            )
            real = {row["id"]: row["fields_found"] for row in data["documents"] if row["id"].startswith("F2_")}
            hits = sum(real[key]["vendor_name"] for key in ("F2_03", "F2_05"))
            checks = [real["F2_03"]["total_amount"], real["F2_05"]["total_amount"], real["F2_04"]["title"]]
            handwriting.append(f"{prefix} {hits} | " + " | ".join("Khớp" if x else "Sai hoặc thiếu" for x in checks) + " |")

    table.extend([
        "", "¹ Cùng khớp tên, ngày và tổng tiền trên một hóa đơn. CER và WER tính cả sai thứ tự đọc trong bảng.",
        "", "Cấu hình có tiền xử lý dùng chỉnh nghiêng và tăng tương phản cục bộ. Máy i5-11400H, "
        "4 luồng, thời gian sau làm nóng, bao gồm tiền xử lý. Hai bản VietOCR dùng detector PP-OCRv5 Mobile. "
        "RSS của Tesseract ghi riêng Python / CLI. CLI khởi động lại mỗi trang. "
        "Đây là phép đo local một lượt trên từng cấu hình, có thể dao động theo tải máy.",
        "", *handwriting, "",
    ])
    (OUT / "report.md").write_text("\n".join(table), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--after", type=Path)
    args = parser.parse_args()
    if args.before is None and args.after is None:
        legacy_report()
        return
    if args.before is None or args.after is None:
        parser.error("--before and --after must be supplied together")
    try:
        before = json.loads(args.before.read_text(encoding="utf-8"))
        after = json.loads(args.after.read_text(encoding="utf-8"))
        print(compare_runs(before, after))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
