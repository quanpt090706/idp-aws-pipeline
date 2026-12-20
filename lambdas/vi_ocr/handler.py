"""Synchronous invoice routing step. Keep OCR pixels and model weights out of Step Functions."""

import io
import json
import os
import time
from functools import lru_cache

try:
    import resource
except ImportError:
    resource = None

import boto3
import pymupdf

from lambdas.parse.handler import MAX_CALLBACK_BYTES, _record_inspection, store_result
from lambdas.parse.parsers import parse_invoice_vi
from lambdas.parse.parsers.inspection import inspect_document, ocr_text
from lambdas.parse.pdf_text import _ocr_reason


_PHASE_DEFAULTS = {
    "model_load_ms": 0, "model_cache_hit": False, "runtime_import_ms": 0,
    "preprocess_ms": 0, "recognition_ms": 0, "ocr_pages": 0, "render_ms": 0, "parse_ms": 0,
    "pdf_text_ms": 0, "detection_ms": 0, "crop_ms": 0, "transcription_ms": 0,
}
_TIMINGS = _PHASE_DEFAULTS.copy()
_cold_start = True


def _elapsed_ms(start):
    return (time.perf_counter() - start) * 1000


def _text_cells(page):
    flags = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_USE_CID_FOR_UNKNOWN_UNICODE
    cells = []
    for block in page.get_text("dict", flags=flags, sort=True)["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            if text:
                x0, y0, x1, y1 = line["bbox"]
                cells.append({"text": text, "polygon": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]})
    text = " ".join(cell["text"] for cell in cells)
    if _ocr_reason(text):
        return []
    # A digital stamp/header on a scan can pass the character-count threshold.
    bounds = page.rect * page.derotation_matrix
    if any((pymupdf.Rect(img["bbox"]) & bounds).get_area() > bounds.get_area() / 2
           for img in page.get_image_info()):
        if len(cells) < 4:
            return []
        # Count overlapping lines at the same height once, including multi-column text.
        spans = sorted((max(bounds.y0, cell["polygon"][0][1]), min(bounds.y1, cell["polygon"][2][1]))
                       for cell in cells)
        covered, end = 0, bounds.y0
        for top, bottom in spans:
            covered += max(0, bottom - max(top, end))
            end = max(end, bottom)
        if covered < bounds.height * 0.15:
            return []
    return cells


@lru_cache(maxsize=1)
def _ocr_runtime():
    # Import the OCR stack only when a page actually requires recognition.
    start = time.perf_counter()
    import numpy as np
    from . import engine

    engine.load_runtime()
    _TIMINGS["runtime_import_ms"] = _elapsed_ms(start)
    return np, engine


def _recognize(image):
    np, engine = _ocr_runtime()
    misses = engine.make_reader.cache_info().misses
    reader = engine.make_reader()
    cache_hit = engine.make_reader.cache_info().misses == misses
    if _TIMINGS["ocr_pages"] == 1:
        _TIMINGS["model_cache_hit"] = cache_hit
    if not cache_hit:
        _TIMINGS["model_load_ms"] += engine.LOAD_STATS["model_load_ms"]

    start = time.perf_counter()
    pixels = np.asarray(image, dtype=np.uint8)[:, :, ::-1].copy()
    prepared = engine.preprocess(pixels)
    _TIMINGS["preprocess_ms"] += _elapsed_ms(start)
    start = time.perf_counter()
    cells = reader(prepared, timings=_TIMINGS)
    _TIMINGS["recognition_ms"] += _elapsed_ms(start)
    return cells


def _scan_page(page):
    from PIL import Image

    start = time.perf_counter()
    scale = min(150 / 72, 2500 / max(page.rect.width, page.rect.height))
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, alpha=False)
    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    _TIMINGS["render_ms"] += _elapsed_ms(start)
    _TIMINGS["ocr_pages"] += 1
    return _recognize(image)


def read_invoice(content, content_type, requested):
    """Return None for Textract. Keep original page ordering in mixed PDFs."""
    if content_type == "application/pdf":
        start = time.perf_counter()
        with pymupdf.open(stream=content, filetype="pdf") as pdf:
            if not pdf.is_pdf or pdf.needs_pass or not pdf.page_count:
                raise ValueError("Unreadable PDF")
            pages = [_text_cells(page) for page in pdf]
            _TIMINGS["pdf_text_ms"] += _elapsed_ms(start)
            sources = ["PDF_TEXT" if cells else "VIETOCR" for cells in pages]
            for i, cells in enumerate(pages):
                if not cells:
                    pages[i] = _scan_page(pdf[i])
    else:
        from PIL import Image, ImageOps

        start = time.perf_counter()
        with Image.open(io.BytesIO(content), formats=["PNG", "JPEG"]) as image:
            if image.width * image.height > 30_000_000:
                raise ValueError("Image exceeds the OCR pixel budget")
            image.thumbnail((2500, 2500))
            prepared = ImageOps.exif_transpose(image).convert("RGB")
        _TIMINGS["preprocess_ms"] += _elapsed_ms(start)
        _TIMINGS["ocr_pages"] += 1
        pages = [_recognize(prepared)]
        sources = ["VIETOCR"]

    raw = {"pages": pages, "page_sources": sources}
    signals = inspect_document(ocr_text(raw))
    if signals.language == "en" or (signals.language == "UNKNOWN" and requested != "vi"):
        return None
    raw["engine"] = sources[0] if len(set(sources)) == 1 else "PDF_TEXT+VIETOCR"
    return raw, signals


def process(event):
    doc = event["document"]
    execution = event["execution_id"]
    table = os.environ["DOCUMENTS_TABLE"]
    bucket = os.environ["UPLOAD_BUCKET"]
    user, document_id = doc["user_id"], doc["document_id"]
    key = f"uploads/{user}/{document_id}/{doc['file_name']}"
    if (not execution or doc["document_type"] != "INVOICE" or doc["bucket"] != bucket
            or doc["key"] != key or not 0 < doc["size_bytes"] <= 10 * 1024 * 1024):
        raise ValueError("Invalid invoice input")
    record = boto3.resource("dynamodb").Table(table).get_item(
        Key={"PK": f"USER#{user}", "SK": f"DOC#{document_id}"}, ConsistentRead=True
    ).get("Item", {})
    expected = {
        "sfn_execution_id": execution, "status": "PROCESSING", "document_type": "INVOICE",
        "s3_key": key, "object_etag": doc["etag"], "size_bytes": doc["size_bytes"],
    }
    if any(record.get(k) != v for k, v in expected.items()):
        raise ValueError("Document does not match the running workflow")
    obj = boto3.client("s3").get_object(Bucket=bucket, Key=key, IfMatch=doc["etag"])
    with obj["Body"] as stream:
        if obj["ContentLength"] != doc["size_bytes"] or obj["ContentType"] != doc["content_type"]:
            raise ValueError("Upload changed since validation")
        content = stream.read()
    result = read_invoice(content, doc["content_type"], record.get("requested_language", "AUTO"))
    if result is None:
        return {"route": "TEXTRACT"}
    raw, signals = result
    language, order = _record_inspection(
        table, doc, "INVOICE", signals, engine=raw["engine"], execution_id=execution
    )
    parsed = normalize_invoice(raw, signals, language, order)
    output = store_result(os.environ["S3_RESULTS_BUCKET"], user, document_id, raw, parsed)
    output["route"] = raw["engine"]
    if len(json.dumps(output, ensure_ascii=False).encode()) > MAX_CALLBACK_BYTES:
        raise ValueError("Invoice exceeds workflow payload budget")
    return output


def normalize_invoice(raw, signals, language, order):
    start = time.perf_counter()
    parsed = parse_invoice_vi(raw, requested_date_order=order, date_evidence=signals.date_orders)
    _TIMINGS["parse_ms"] += _elapsed_ms(start)
    if raw["engine"] == "PDF_TEXT":
        # The workflow requires numeric confidence. No OCR model scored these fields.
        parsed["warnings"] = [w for w in parsed["warnings"] if w["code"] != "MISSING_CONFIDENCE"]
        parsed["warnings"].append({
            "code": "PDF_TEXT_UNSCORED", "field": "document",
            "message": "Đọc trực tiếp lớp chữ PDF, không có điểm OCR. Hãy đối chiếu bản gốc.",
        })
    parsed["warnings"].extend(signals.warnings(language, "INVOICE"))
    return parsed


def lambda_handler(event, context):
    global _cold_start

    start = time.perf_counter()
    _TIMINGS.update(_PHASE_DEFAULTS)
    cold_start, _cold_start = _cold_start, False
    route = None
    try:
        result = process(event)
        route = result["route"]
        return result
    finally:
        print(json.dumps({
            "route": route, "elapsed_ms": round(_elapsed_ms(start), 2),
            "peak_rss_mib": (
                round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
                if resource is not None else None
            ),
            "cold_start": cold_start, "aws_request_id": getattr(context, "aws_request_id", None),
            **{key: round(value, 2) if key.endswith("_ms") else value for key, value in _TIMINGS.items()},
        }))
