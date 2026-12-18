"""Offline image smoke test. Mount the synthetic corpus only, without AWS credentials."""

import argparse
import hashlib
import json
import multiprocessing
import os
import platform
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

try:
    import resource
except ImportError:
    resource = None


CASES = (
    ("vat", "clean", "pdf"),
    ("retail", "clean", "scan"),
    ("service", "clean", "pdf"),
    ("receipt", "clean", "image"),
)


def select_samples(samples):
    selected = []
    missing = []
    for layout, quality, input_type in CASES:
        field = "pdf" if input_type == "pdf" else "image"
        sample = next((row for row in samples if row.get("layout") == layout
                       and row.get("quality") == quality and row.get(field)), None)
        if sample is None:
            missing.append(f"{layout}/{quality}/{input_type} ({field} path required)")
        else:
            selected.append((sample, input_type, sample[field]))
    if missing:
        raise ValueError("Missing smoke samples in manifest: " + ", ".join(missing))
    if len({sample["id"] for sample, _, _ in selected}) != len(selected):
        raise ValueError("Selected smoke samples must have unique ids")
    return selected


def load_input(path, input_type):
    blob = path.read_bytes()
    if input_type == "scan":
        import pymupdf

        with pymupdf.open() as pdf:
            image = pymupdf.Pixmap(blob)
            page = pdf.new_page(width=image.width * 72 / 150, height=image.height * 72 / 150)
            page.insert_image(page.rect, stream=blob)
            blob = pdf.tobytes(no_new_id=True)
    if input_type in ("pdf", "scan"):
        return blob, "application/pdf"
    return blob, "image/jpeg" if path.suffix.lower() in (".jpg", ".jpeg") else "image/png"


def elapsed_ms(start):
    return (time.perf_counter() - start) * 1000


def measure_sample(sample, input_type, path, repeats):
    start = time.perf_counter()
    from lambdas.vi_ocr import handler
    from lambdas.parse.handler import _result_status
    from lambdas.parse.parsers import parse_invoice_vi
    handler_import_ms = elapsed_ms(start)
    blob, content_type = load_input(path, input_type)
    handler_timings = getattr(handler, "_TIMINGS", None)

    # Time reader initialization without changing the handler's recognition path.
    engine_import_ms = 0.0
    model_load_ms = 0.0

    def timed_recognize(image):
        nonlocal engine_import_ms
        tick = time.perf_counter()
        from lambdas.vi_ocr import engine
        engine_import_ms += elapsed_ms(tick)

        make_reader = engine.make_reader

        def timed_make_reader(*args, **kwargs):
            nonlocal model_load_ms
            tick = time.perf_counter()
            reader = make_reader(*args, **kwargs)
            model_load_ms += elapsed_ms(tick)
            return reader

        with patch.object(engine, "make_reader", timed_make_reader):
            return recognize(image)

    def read():
        tick = time.perf_counter()
        response = handler.read_invoice(blob, content_type, "AUTO")
        duration = elapsed_ms(tick)
        if response is None:
            raise ValueError(f"{sample['id']} was routed to Textract")
        return (*response, duration)

    def check(raw, signals):
        result = parse_invoice_vi(raw, date_evidence=signals.date_orders)
        result["warnings"].extend(signals.warnings("AUTO", "INVOICE"))
        matched = [k for k in ("vendor_name", "invoice_date", "total_amount", "currency")
                   if result["extracted"][k] == sample["fields"][k]]
        status = _result_status(result)
        assert signals.language == "vi" and signals.document_type == "INVOICE", sample["id"]
        assert status == "NEEDS_REVIEW" or len(matched) == 4, sample["id"]
        return status, matched

    measure_legacy_reader = nullcontext()
    if handler_timings is None:
        recognize = handler._recognize
        measure_legacy_reader = patch.object(handler, "_recognize", timed_recognize)
    with measure_legacy_reader:
        raw, signals, duration = read()
    timings = {**(handler_timings or {}), **(raw.get("timings") or {})}
    runtime_import_ms = timings.get("runtime_import_ms", engine_import_ms)
    first_call = {
        "import_ms": timings.get("import_ms", handler_import_ms + runtime_import_ms),
        "model_load_ms": timings.get("model_load_ms", model_load_ms),
        "recognition_ms": timings.get("recognition_ms", duration - model_load_ms - engine_import_ms),
        "total_ms": handler_import_ms + duration,
    }
    status, matched = check(raw, signals)
    warm_ms = []
    for _ in range(repeats):
        repeated, signals, duration = read()
        warm_ms.append(duration)
        check(repeated, signals)
    return {
        "input_type": input_type,
        "input_sha256": hashlib.sha256(blob).hexdigest(),
        "first_call": first_call,
        "warm_ms": warm_ms,
        "route": raw["engine"],
        "status": status,
        "matched": matched,
        "pages": raw["pages"],
        "peak_rss_mib": (
            round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
            if resource is not None else None
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--build-id", default=os.environ.get("IMAGE_DIGEST"))
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()
    if args.repeats < 0:
        parser.error("--repeats must be nonnegative")
    if args.output is not None and not args.build_id:
        parser.error("--output requires --build-id or IMAGE_DIGEST")
    try:
        manifest = json.loads((args.root / "ground_truth.json").read_text(encoding="utf-8"))
        selected = select_samples(manifest["samples"])
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    missing_files = [str(args.root / path) for _, _, path in selected if not (args.root / path).is_file()]
    if missing_files:
        parser.error("Missing smoke inputs: " + ", ".join(missing_files))

    sys.path.insert(0, str(Path.cwd()))
    record = {
        "build_id": args.build_id,
        "runtime": {
            "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS"),
            "MKL_NUM_THREADS": os.environ.get("MKL_NUM_THREADS"),
            "cpu_count": os.cpu_count(),
            "python_version": platform.python_version(),
        },
        "samples": {},
    }
    # Start a fresh interpreter for each first call, then repeat inside that worker.
    with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"),
                             max_tasks_per_child=1) as pool:
        for sample, input_type, path in selected:
            row = pool.submit(measure_sample, sample, input_type, args.root / path, args.repeats).result()
            record["samples"][sample["id"]] = row
            print(json.dumps({"id": sample["id"], **{k: v for k, v in row.items() if k != "pages"}}),
                  flush=True)
    if args.output is not None:
        args.output.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
