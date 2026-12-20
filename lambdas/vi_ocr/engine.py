"""CPU inference shared with the local Vietnamese OCR benchmark."""

from functools import lru_cache
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
from PIL import Image

MODELS = Path(".tools/vi")
DET = "PP-OCRv5_mobile_det"
LOAD_STATS = {"model_load_ms": 0}


def preprocess(image, *, deskew=True):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    if deskew:
        # Estimate small skew from text baselines by maximizing horizontal ink concentration.
        scale = min(1, 650 / gray.shape[1])
        thumb = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        _, ink = cv2.threshold(thumb, 0, 1, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
        h, w = ink.shape

        def alignment(angle):
            matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
            rotated = cv2.warpAffine(ink, matrix, (w, h), flags=cv2.INTER_NEAREST)
            return np.var(rotated.sum(axis=1))

        angle = max(np.arange(-5, 5.1, 0.25), key=alignment)
        h, w = gray.shape
        if angle:
            matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
            gray = cv2.warpAffine(gray, matrix, (w, h), borderValue=255)
    w = gray.shape[1]
    if w < 650:
        gray = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def crop_line(image, box):
    tl, tr, br, bl = box
    w = max(2, round(float(np.linalg.norm(tr - tl))))
    h = max(2, round(float(np.linalg.norm(bl - tl))))
    dest = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    matrix = cv2.getPerspectiveTransform(box, dest)
    crop = cv2.warpPerspective(image, matrix, (w, h), borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB))


@lru_cache(maxsize=1)
def load_runtime():
    from paddleocr import TextDetection
    import torch
    import yaml
    from vietocr.tool.predictor import Predictor

    return TextDetection, torch, yaml, Predictor


@lru_cache(maxsize=1)
def make_reader(name="transformer", threads=2):
    start = perf_counter()
    TextDetection, torch, yaml, Predictor = load_runtime()
    torch.set_num_threads(threads)
    config = yaml.safe_load((MODELS / "base.yml").read_text(encoding="utf-8"))
    config.update(yaml.safe_load((MODELS / f"vgg-{name}.yml").read_text(encoding="utf-8")))
    config.update(device="cpu", weights=str(MODELS / f"vgg_{name}.pth"))
    config["cnn"]["pretrained"] = False
    reader = Predictor(config)
    detector = TextDetection(
        model_name=DET, model_dir=str(Path(".tools/paddleocr-models") / (DET + "_infer")),
        device="cpu", cpu_threads=threads, enable_mkldnn=True,
    )

    def vietocr(image, *, timings=None):
        start = perf_counter()
        result = detector.predict(image, limit_side_len=1280, limit_type="max")[0]
        if timings is not None:
            timings["detection_ms"] += (perf_counter() - start) * 1000
        start = perf_counter()
        boxes = [np.float32(box) for box in result["dt_polys"]]
        if not boxes:
            return []
        # Read across each row, grouping cells by vertical center.
        boxes.sort(key=lambda b: b[:, 1].mean())
        rows = []
        for box in boxes:
            if not rows or box[:, 1].mean() - rows[-1][0][:, 1].mean() > np.ptp(box[:, 1]) * 0.55:
                rows.append([])
            rows[-1].append(box)
        boxes = [box for row in rows for box in sorted(row, key=lambda b: b[:, 0].mean())]
        crops = [crop_line(image, box) for box in boxes]
        if timings is not None:
            timings["crop_ms"] += (perf_counter() - start) * 1000
        start = perf_counter()
        texts, scores = [], []
        for offset in range(0, len(crops), 48):
            batch, probs = reader.predict_batch(crops[offset:offset + 48], return_prob=True)
            texts.extend(batch)
            scores.extend(probs)
        if timings is not None:
            timings["transcription_ms"] += (perf_counter() - start) * 1000
        return [
            dict(text=text, polygon=box.tolist(), confidence=float(score) if np.isfinite(score) else None)
            for text, box, score in zip(texts, boxes, scores, strict=True)
        ]

    LOAD_STATS["model_load_ms"] = (perf_counter() - start) * 1000
    return vietocr
