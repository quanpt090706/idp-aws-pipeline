"""Offline image smoke test. Mount the synthetic corpus only, without AWS credentials."""

import json
import pymupdf
import resource
import sys
import time
from pathlib import Path

start = time.perf_counter()
sys.path.insert(0, str(Path.cwd()))
from lambdas.vi_ocr.handler import read_invoice
from lambdas.parse.handler import _result_status
from lambdas.parse.parsers import parse_invoice_vi

root = Path(sys.argv[1])
samples = json.loads((root / "ground_truth.json").read_text(encoding="utf-8"))["samples"]
print(json.dumps({"init_ms": round(1000 * (time.perf_counter() - start))}))
for index, typ in [(0, "pdf"), (0, "pdf"), (12, "scan"), (12, "scan"), (24, "pdf"), (36, "image")]:
    sample = samples[index]
    blob = (root / sample["image" if typ == "scan" else typ]).read_bytes()
    if typ == "scan":
        with pymupdf.open() as pdf:
            image = pymupdf.Pixmap(blob)
            page = pdf.new_page(width=image.width * 72 / 150, height=image.height * 72 / 150)
            page.insert_image(page.rect, stream=blob)
            blob = pdf.tobytes()
            typ = "pdf"
    tick = time.perf_counter()
    raw, signals = read_invoice(blob, "application/pdf" if typ == "pdf" else "image/png", "AUTO")
    result = parse_invoice_vi(raw, date_evidence=signals.date_orders)
    result["warnings"].extend(signals.warnings("AUTO", "INVOICE"))
    matched = [k for k in ("vendor_name", "invoice_date", "total_amount", "currency")
               if result["extracted"][k] == sample["fields"][k]]
    status = _result_status(result)
    print(json.dumps({
        "id": sample["id"], "route": raw["engine"], "status": status, "matched": matched,
        "duration_ms": round(1000 * (time.perf_counter() - tick)),
        "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
    }), flush=True)
    assert signals.language == "vi" and signals.document_type == "INVOICE"
    assert status == "NEEDS_REVIEW" or len(matched) == 4
