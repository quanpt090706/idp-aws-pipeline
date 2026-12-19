"""Run one CPU OCR configuration per process from the repository root."""
import argparse
import hashlib
import json
import os
import resource
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from lambdas.vi_ocr.engine import DET, MODELS, make_reader, preprocess

from benchmark import cpu_name, load_pixels, peak_memory_mib, read_json, score_sample, summarize

ROOT = Path("tests/samples/ocr/benchmark_vi")


def tesseract(image):
    data = cv2.imencode(".png", image)[1].tobytes()
    proc = subprocess.run(
        ["tesseract", "stdin", "stdout", "--tessdata-dir", str(MODELS), "-l", "vie", "--psm", "6"],
        input=data, capture_output=True, check=True, env=dict(os.environ, OMP_THREAD_LIMIT="4"),
    )
    return [{"text": line} for line in proc.stdout.decode().splitlines() if line.strip()]


def make_engine(name):
    from paddleocr import PaddleOCR

    model_dir = str(Path(".tools/paddleocr-models") / (DET + "_infer"))
    options = dict(device="cpu", cpu_threads=4, enable_mkldnn=True)
    if name == "paddle":
        engine = PaddleOCR(
            **options, use_doc_orientation_classify=False, use_doc_unwarping=False,
            use_textline_orientation=False, text_det_limit_side_len=1280, text_det_limit_type="max",
            text_detection_model_name=DET, text_detection_model_dir=model_dir,
            text_recognition_model_name="latin_PP-OCRv5_mobile_rec",
            text_recognition_model_dir=".tools/paddleocr-models/latin_PP-OCRv5_mobile_rec_infer",
        )

        def paddle(image):
            result = engine.predict(image)[0]
            return [dict(text=text, polygon=np.asarray(box).tolist())
                    for text, box in zip(result["rec_texts"], result["rec_polys"], strict=True)]

        return paddle

    return make_reader(name, threads=4)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=("tesseract", "seq2seq", "transformer", "paddle"))
    parser.add_argument("--prep", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "comparison")
    args = parser.parse_args()
    os.environ.update(OMP_NUM_THREADS="1", PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True",
                      PADDLE_PDX_CACHE_HOME=str(Path(".tools/paddlex-cache").resolve()))
    cv2.setNumThreads(1)
    refs = [ROOT / name for name in ("ground_truth.json", "real_ground_truth.json", "hard_case.json")]
    samples = [sample for ref in refs for sample in read_json(ref)["samples"]]
    name = args.engine + ("-prep" if args.prep else "-raw")
    started = time.perf_counter()
    run = tesseract if args.engine == "tesseract" else make_engine(args.engine)
    init = time.perf_counter() - started

    def infer(pixels):
        return [run(preprocess(page) if args.prep else page) for page in pixels]

    infer(load_pixels(ROOT, samples[0]))
    groups = defaultdict(list)
    rows = []
    for i, sample in enumerate(samples, 1):
        pixels = load_pixels(ROOT, sample)
        start = time.perf_counter()
        pages = infer(pixels)
        seconds = time.perf_counter() - start
        group = sample["quality"] if sample["quality"] in ("hard", "handwritten_scan") else "synthetic"
        row = dict(id=sample["id"], pages=pages, inference_seconds=round(seconds, 4),
                   quality=sample["quality"], **score_sample(sample, pages))
        groups[group].append(row)
        if group == "synthetic":
            groups[sample["quality"]].append(row)
        rows.append(row)
        if i % 10 == 0 or i == len(samples):
            print(name, i, round(seconds, 2), flush=True)
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    report = dict(engine=name, cpu=cpu_name(), init_seconds=init, peak_rss_mib=peak_memory_mib(),
                  child_peak_mib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024,
                  references={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in refs},
                  summary={k: summarize(v) for k, v in groups.items()}, documents=rows)
    (output / f"{name}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
