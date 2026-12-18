"""Verify all eight comparison runs and summarize counts and CPU measurements."""
import hashlib
import json
from pathlib import Path

from benchmark import read_json, score_sample, summarize

ROOT = Path("tests/samples/ocr/benchmark_vi")
OUT = ROOT / "comparison"
NAMES = {"paddle": "PP-OCRv5 Latin", "seq2seq": "VietOCR Seq2Seq",
         "transformer": "VietOCR Transformer", "tesseract": "Tesseract vie"}
FIELDS = ["vendor_name", "invoice_date", "total_amount", "currency", "invoice_number"]


def main():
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


if __name__ == "__main__":
    main()
