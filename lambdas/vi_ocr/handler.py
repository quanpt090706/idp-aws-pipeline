"""Synchronous invoice routing step. Keep OCR pixels and model weights out of Step Functions."""

import io
import json
import os
import time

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
    if (len(cells) < 4 and any(pymupdf.Rect(img["bbox"]).get_area() > page.rect.get_area() / 2
                               for img in page.get_image_info())):
        return []
    return cells


def _recognize(image):
    # Import both large runtimes only when a page actually requires recognition.
    import numpy as np
    from .engine import make_reader, preprocess

    pixels = np.asarray(image, dtype=np.uint8)[:, :, ::-1].copy()
    return make_reader()(preprocess(pixels))


def _scan_page(page):
    from PIL import Image

    scale = min(150 / 72, 2500 / max(page.rect.width, page.rect.height))
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, alpha=False)
    return _recognize(Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples))


def read_invoice(content, content_type, requested):
    """Return None for Textract. Keep original page ordering in mixed PDFs."""
    if content_type == "application/pdf":
        with pymupdf.open(stream=content, filetype="pdf") as pdf:
            if not pdf.is_pdf or pdf.needs_pass or not pdf.page_count:
                raise ValueError("Unreadable PDF")
            pages = [_text_cells(page) for page in pdf]
            native = inspect_document(ocr_text({"pages": pages}))
            if native.language == "en":
                return None
            sources = ["PDF_TEXT" if cells else "VIETOCR" for cells in pages]
            for i, cells in enumerate(pages):
                if not cells:
                    pages[i] = _scan_page(pdf[i])
    else:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(content), formats=["PNG", "JPEG"]) as image:
            if image.width * image.height > 30_000_000:
                raise ValueError("Image exceeds the OCR pixel budget")
            image.thumbnail((2500, 2500))
            pages = [_recognize(ImageOps.exif_transpose(image).convert("RGB"))]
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
    parsed = parse_invoice_vi(raw, requested_date_order=order, date_evidence=signals.date_orders)
    if raw["engine"] == "PDF_TEXT":
        # The workflow requires numeric confidence. No OCR model scored these fields.
        parsed["warnings"] = [w for w in parsed["warnings"] if w["code"] != "MISSING_CONFIDENCE"]
        parsed["warnings"].append({
            "code": "PDF_TEXT_UNSCORED", "field": "document",
            "message": "Đọc trực tiếp lớp chữ PDF, không có điểm OCR. Hãy đối chiếu bản gốc.",
        })
    parsed["warnings"].extend(signals.warnings(language, "INVOICE"))
    output = store_result(os.environ["S3_RESULTS_BUCKET"], user, document_id, raw, parsed)
    output["route"] = raw["engine"]
    if len(json.dumps(output, ensure_ascii=False).encode()) > MAX_CALLBACK_BYTES:
        raise ValueError("Invoice exceeds workflow payload budget")
    return output


def lambda_handler(event, context):
    start = time.monotonic()
    result = process(event)
    print(json.dumps({
        "route": result["route"], "elapsed_ms": round((time.monotonic() - start) * 1000),
        "peak_rss_mib": (
            round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
            if resource is not None else None
        ),
    }))
    return result
