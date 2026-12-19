"""Measure PP-OCRv5 CPU inference against synthetic and human-reviewed references."""

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import re
import resource
import statistics
import sys
import time
import unicodedata
from collections import defaultdict
from pathlib import Path

import numpy
import pymupdf
from PIL import Image
from rapidfuzz.distance import Levenshtein


MODELS = {
    "text_detection": "PP-OCRv5_mobile_det",
    "text_recognition": "latin_PP-OCRv5_mobile_rec",
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_pixels(root, sample):
    if sample.get("image"):
        with Image.open(root / sample["image"]) as image:
            return [numpy.asarray(image.convert("RGB"))[:, :, ::-1].copy()]
    with pymupdf.open(root / sample["pdf"]) as document:
        return [
            numpy.frombuffer(pixmap.samples, dtype=numpy.uint8)
            .reshape(pixmap.height, pixmap.width, 3)[:, :, ::-1].copy()
            for page in document
            for pixmap in [page.get_pixmap(dpi=150, alpha=False)]
        ]


def normalize(text):
    return " ".join(unicodedata.normalize("NFC", text).split())


def peak_memory_mib():
    # Linux reports ru_maxrss in KiB and macOS reports bytes.
    divisor = 1024 ** (2 if sys.platform == "darwin" else 1)
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / divisor, 1)


def cpu_name():
    proc_cpuinfo = Path("/proc/cpuinfo")
    if proc_cpuinfo.exists():
        for line in proc_cpuinfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    return platform.processor() or platform.machine()


def predict(engine, pixels):
    started = time.perf_counter()
    results = engine.predict(pixels)
    elapsed = time.perf_counter() - started
    if len(results) != len(pixels):
        raise RuntimeError(f"Expected {len(pixels)} OCR page results, got {len(results)}")
    pages = []
    for result in results:
        lines = [
            {"text": text, "confidence": float(score), "polygon": numpy.asarray(polygon).tolist()}
            for text, score, polygon in zip(
                result["rec_texts"], result["rec_scores"], result["rec_polys"], strict=True,
            )
        ]
        pages.append(lines)
    return pages, elapsed


def score_sample(sample, pages):
    text = normalize(" ".join(line["text"] for page in pages for line in page))
    printed_fields = sample["printed_fields"]
    found = {}
    for field, value in printed_fields.items():
        target = normalize(value).casefold()
        found[field] = bool(re.search(rf"(?<!\w){re.escape(target)}(?!\w)", text.casefold()))
    reference = normalize(" ".join(sample.get("reference_lines", [])))
    return {
        "fields_found": found,
        "reference_characters": len(reference),
        "character_edits": Levenshtein.distance(reference, text) if reference else None,
        "reference_words": len(reference.split()),
        "word_edits": Levenshtein.distance(reference.split(), text.split()) if reference else None,
    }


def summarize(rows):
    latency = sorted(row["inference_seconds"] for row in rows)
    reference_characters = sum(row["reference_characters"] for row in rows)
    reference_words = sum(row["reference_words"] for row in rows)
    fields = defaultdict(lambda: {"found": 0, "evaluated": 0})
    for row in rows:
        for field, found in row["fields_found"].items():
            fields[field]["found"] += found
            fields[field]["evaluated"] += 1
    return {
        "documents": len(rows), "pages": sum(len(row["pages"]) for row in rows),
        "character_error_rate": (
            sum(row["character_edits"] or 0 for row in rows) / reference_characters
            if reference_characters else None
        ),
        "word_error_rate": (
            sum(row["word_edits"] or 0 for row in rows) / reference_words
            if reference_words else None
        ),
        "field_value_recall": {
            key: dict(counts, recall=counts["found"] / counts["evaluated"])
            for key, counts in sorted(fields.items())
        },
        "inference_seconds": {
            "total": round(sum(latency), 4),
            "mean": round(statistics.mean(latency), 4),
            "p50": round(statistics.median(latency), 4),
            "p95": round(latency[math.ceil(0.95 * len(latency)) - 1], 4),
            "min": latency[0], "max": latency[-1],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("tests/samples/ocr/benchmark_vi"))
    parser.add_argument("--model-root", type=Path, default=Path(".tools/paddleocr-models"))
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--mkldnn", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--limit", type=int, help="Run only the first N synthetic samples for a smoke test.")
    args = parser.parse_args()
    if args.threads < 1 or (args.limit is not None and args.limit < 1):
        parser.error("thread count and sample limit must be positive")

    manifest_path = args.dataset / "ground_truth.json"
    manifest = read_json(manifest_path)
    real_path = args.dataset / "real_ground_truth.json"
    real_samples = read_json(real_path)["samples"] if real_path.is_file() else []
    samples = [
        ("synthetic", sample) for sample in manifest["samples"][:args.limit]
    ] + [("real_scans", sample) for sample in real_samples if args.limit is None]
    if not samples:
        parser.error("the benchmark requires at least one sample")

    model_dirs = {role: args.model_root / f"{name}_infer" for role, name in MODELS.items()}
    model_hashes = {}
    for role, directory in model_dirs.items():
        if not all((directory / f"inference.{ext}").is_file() for ext in ("json", "yml", "pdiparams")):
            parser.error(f"missing model files in {directory}")
        model_hashes[role] = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(directory.glob("inference.*"))
        }

    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(Path(".tools/paddlex-cache").resolve()))
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

    started = time.perf_counter()
    from paddleocr import PaddleOCR

    engine = PaddleOCR(
        device="cpu", cpu_threads=args.threads, enable_mkldnn=args.mkldnn,
        use_doc_orientation_classify=False, use_doc_unwarping=False,
        use_textline_orientation=False,
        text_det_limit_side_len=1280, text_det_limit_type="max",
        **{f"{role}_model_name": name for role, name in MODELS.items()},
        **{f"{role}_model_dir": str(path) for role, path in model_dirs.items()},
    )
    init_seconds = time.perf_counter() - started
    _, warmup_seconds = predict(engine, load_pixels(args.dataset, samples[0][1]))

    rows = []
    groups = defaultdict(list)
    for index, (dataset, sample) in enumerate(samples, start=1):
        before_load = time.perf_counter()
        pixels = load_pixels(args.dataset, sample)
        load_seconds = time.perf_counter() - before_load
        pages, inference_seconds = predict(engine, pixels)
        row = {
            "id": sample["id"], "dataset": dataset, "quality": sample["quality"],
            "layout": sample.get("layout"), "pages": pages,
            "input_seconds": round(load_seconds, 4), "inference_seconds": round(inference_seconds, 4),
            **score_sample(sample, pages),
        }
        rows.append(row)
        groups[dataset].append(row)
        if dataset == "synthetic":
            groups[f"quality:{sample['quality']}"].append(row)
            groups[f"layout:{sample['layout']}"].append(row)
        print(f"[{index}/{len(samples)}] {sample['id']} {inference_seconds:.2f}s", flush=True)

    metadata = {
        "python": platform.python_version(), "cpu": cpu_name(), "platform": platform.platform(),
        "versions": {name: importlib.metadata.version(name) for name in (
            "paddlepaddle", "paddleocr", "paddlex", "PyMuPDF", "Pillow", "rapidfuzz", "numpy",
        )},
        "seed": manifest["seed"],
        "ground_truth_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "models": MODELS, "model_file_sha256": model_hashes,
        "cpu_threads": args.threads, "detector_max_side_pixels": 1280,
        "mkldnn": args.mkldnn, "orientation_and_unwarping": False,
        "initialization_seconds": round(init_seconds, 4), "first_inference_seconds": round(warmup_seconds, 4),
        "process_peak_rss_mib": peak_memory_mib(),
    }
    output = args.dataset / ("smoke_result.json" if args.limit else "results.json")
    output.write_text(json.dumps({
        "metadata": metadata, "summary": {key: summarize(data) for key, data in groups.items()},
        "documents": rows,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Results saved to {output}")


if __name__ == "__main__":
    main()
