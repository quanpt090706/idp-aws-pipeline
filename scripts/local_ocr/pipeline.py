"""Local use of the Lambda routing and normalization code."""

import hashlib
import json
import os
import subprocess
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from time import perf_counter

from lambdas.parse.handler import (
    MAX_CALLBACK_BYTES,
    normalize_textract,
    workflow_result,
)
from lambdas.parse.parsers.common import normalize_label
from lambdas.parse.parsers.inspection import inspect_document, ocr_text
from lambdas.validate import rules
from lambdas.vi_ocr import handler as vi

from . import extract
from .layout import Box, Document, Page, line_text
from .verification import verify

MAX_BYTES = 10 * 1024 * 1024
CACHE = Path(os.environ.get("OCR_TEXTRACT_CACHE", ".local-ocr/textract"))


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def versions():
    paths = [
        *Path("scripts/local_ocr").glob("*.py"),
        *Path("lambdas/parse").rglob("*.py"),
        *Path("lambdas/vi_ocr").glob("*.py"),
        Path("lambdas/validate/rules.py"),
        Path("lambdas/document-api/handler.py"),
        Path("lambdas/vi_ocr/requirements.txt"),
        Path("lambdas/vi_ocr/Dockerfile"),
        Path("lambdas/validate/requirements.txt"),
    ]
    code = hashlib.sha256()
    for path in sorted(paths):
        code.update(str(path).encode() + b"\0" + path.read_bytes())
    models = Path("lambdas/vi_ocr/models.sha256").read_bytes()
    runtime = os.environ.get("OCR_RUNTIME", "native")
    packages = {}
    for name in ("PyMuPDF", "pypdf", "vietocr", "paddleocr", "paddlepaddle", "torch"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    if runtime == "native":
        for line in models.decode().splitlines():
            expected, file_name = line.split(maxsplit=1)
            model_file = Path(file_name)
            if not model_file.is_file():
                raise FileNotFoundError(f"Missing pinned model: {model_file}")
            with model_file.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != expected:
                    raise ValueError(f"Model checksum differs: {model_file}")
    try:
        tesseract = subprocess.run(
            ["tesseract", "--version"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        ).stdout.splitlines()[0]
    except (OSError, subprocess.SubprocessError, IndexError) as error:
        raise RuntimeError(
            "Local OCR needs Tesseract with its English language pack."
        ) from error
    return {
        "commit": os.environ.get("OCR_COMMIT", "unknown"),
        "code_sha256": code.hexdigest(),
        "model_manifest_sha256": sha256(models),
        "runtime": runtime,
        "packages": packages,
        "tesseract": tesseract,
        "confidence_threshold": float(os.environ.get("CONFIDENCE_THRESHOLD", "80.0")),
    }


def validate(content, name, kind, content_type):
    for result in (
        rules.validate_document_type(kind),
        rules.validate_basic(name, len(content), MAX_BYTES),
        rules.validate_declared_type(name, content_type),
        rules.validate_content(name, content[: rules.HEADER_BYTES]),
    ):
        if not result.ok:
            return result.reason
    if content_type == "application/pdf":
        return rules.validate_pdf_structure(content).reason
    return None


def cache_path(cache, digest, kind):
    return cache / f"{digest}.{kind.lower()}.json"


def read_capture(cache, digest, kind):
    path = cache_path(cache, digest, kind)
    try:
        capture = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    raw_key = "ExpenseDocuments" if kind == "INVOICE" else "Blocks"
    if (
        capture["sha256"] != digest
        or capture["document_type"] != kind
        or capture["job_status"] not in ("SUCCEEDED", "PARTIAL_SUCCESS")
        or not isinstance(capture["raw"].get(raw_key), list)
        or capture["raw"].get("NextToken")
    ):
        raise ValueError("Invalid Textract capture")
    return capture


SOURCE_LABELS = {
    "PDF_TEXT": "PDF local",
    "NEW_LOCAL_OCR": "OCR local",
    "TEXTRACT_REPLAY": "Textract đã lưu",
}


def replay_pages(raw, count, language):
    blocks = raw.get("Blocks", [])
    if not blocks:
        blocks = [
            block
            for expense in raw.get("ExpenseDocuments", [])
            for block in expense.get("Blocks", [])
        ]
    by_page = {index: [] for index in range(1, count + 1)}
    for block in blocks:
        number = int(block.get("Page") or 1)
        boundary = (block.get("Geometry") or {}).get("BoundingBox", {})
        if (
            block.get("BlockType") != "WORD"
            or not block.get("Text")
            or not boundary
            or number not in by_page
        ):
            continue
        x, y = boundary["Left"], boundary["Top"]
        by_page[number].append(
            Box(
                block["Text"],
                (x, y, x + boundary["Width"], y + boundary["Height"]),
                block.get("Confidence"),
            )
        )
    return [
        Page(number, "TEXTRACT", language, words) for number, words in by_page.items()
    ]


def _cached_layout(pages, parsed, kind):
    if kind == "INVOICE":
        return extract.money_rows(pages)
    local, positions, unresolved = extract.transcript(pages)
    by_key = {}
    for subject, position in zip(local["extracted"]["subjects"], positions):
        key = normalize_label(subject.get("code") or subject.get("name") or "")
        by_key.setdefault(key, []).append(position)
    pairs = []
    for index, subject in enumerate(parsed["extracted"]["subjects"]):
        key = normalize_label(subject.get("code") or subject.get("name") or "")
        matches = by_key.get(key, [])
        if len(matches) == 1:
            pairs.append({**matches[0], "subject_index": index})
    return pairs, unresolved


def process_document(
    content,
    name,
    kind,
    content_type,
    language="AUTO",
    order="AUTO",
    *,
    cache=CACHE,
    verification=True,
    apply_corrections=False,
):
    """Process local inputs and saved Textract responses without calling AWS."""
    start = perf_counter()
    vi._TIMINGS.update(vi._PHASE_DEFAULTS)
    timings = vi._PHASE_DEFAULTS.copy()
    digest = sha256(content)
    result = {"input_sha256": digest}
    raw = None
    try:
        reject = validate(content, name, kind, content_type)
        timings["validation_ms"] = (perf_counter() - start) * 1000
        if reject:
            result.update(status="REJECTED", reject_reason=reject)
            return result, raw

        cache_start = perf_counter()
        capture = read_capture(cache, digest, kind) if cache is not None else None
        timings["replay_read_ms"] = (perf_counter() - cache_start) * 1000
        with Document(content, content_type) as document:
            if capture is not None:
                raw = capture["raw"].copy()
                engine, measurement = "TEXTRACT", "TEXTRACT_REPLAY"
                result.update(
                    textract_model_version=raw.get(
                        "AnalyzeExpenseModelVersion"
                        if kind == "INVOICE"
                        else "AnalyzeDocumentModelVersion"
                    ),
                    textract_capture_method=capture.get("capture_method", "unknown"),
                )
                signals = inspect_document(ocr_text(raw))
                detected = (
                    "vi"
                    if language == "vi" or signals.language in ("vi", "MIXED")
                    else "en"
                )
                pages = replay_pages(raw, document.count, detected)
                parse_start = perf_counter()
                parsed = normalize_textract(
                    raw, kind, signals, language, order, capture["job_status"]
                )
                layout = _cached_layout(pages, parsed, kind) if verification else None
            else:
                pages = document.read(language, timings, invoice=kind == "INVOICE")
                sources = [page.engine for page in pages]
                engine = "+".join(dict.fromkeys(sources))
                measurement = "PDF_TEXT" if engine == "PDF_TEXT" else "NEW_LOCAL_OCR"
                raw = {
                    "layout_pages": [page.raw() for page in pages],
                    "page_sources": sources,
                    "engine": engine,
                }
                signals = inspect_document(
                    [
                        line_text(row)
                        for page in pages
                        for row in extract.visual_rows(page.boxes)
                    ]
                )
                parse_start = perf_counter()
                if kind == "INVOICE":
                    parsed, layout = extract.invoice(pages, signals, language, order)
                else:
                    parsed, positions, unresolved = extract.transcript(pages, document=document)
                    layout = positions, unresolved
                    raw["transcript_cells_reread"] = [
                        {"page": record["page"], "rect": record["rect"],
                         "subject_index": record["subject_index"], "cells": record["cell_reread"]}
                        for record in positions if record.get("cell_reread")
                    ]
                    parsed["warnings"].extend(signals.warnings(language, kind))
                    for index, subject in enumerate(parsed["extracted"]["subjects"]):
                        if subject["score"] is None and subject["letter_grade"] is None:
                            parsed["warnings"].append(
                                {
                                    "code": "GRADE_COLUMN",
                                    "field": f"subjects[{index}].grade",
                                    "message": "Chưa xác định được điểm của môn từ hàng và tiêu đề cột.",
                                }
                            )
            timings["parse_ms"] = (perf_counter() - parse_start) * 1000
            result.update(
                ocr_engine=engine,
                measurement=measurement,
                ocr_source=SOURCE_LABELS[measurement],
            )
            if verification:
                audit = verify(
                    document, pages, parsed, kind, layout, apply=apply_corrections
                )
                timings.update(audit["timings"])
                raw["verification"] = audit
                result["verification"] = {
                    "attempt_count": audit["attempt_count"],
                    "records": [
                        {
                            key: value
                            for key, value in record.items()
                            if key != "evidence"
                        }
                        for record in audit["records"]
                    ],
                }
        workflow = workflow_result(raw, parsed)
        if len(json.dumps(workflow, ensure_ascii=False).encode()) > MAX_CALLBACK_BYTES:
            raise ValueError("Normalized result exceeds the safe payload size")
        result.update(
            workflow,
            detected_language=signals.language,
            detected_document_type=signals.document_type,
            effective_language=signals.language
            if signals.language in ("vi", "en")
            else "UNKNOWN",
        )
        if engine == "PDF_TEXT":
            result.pop("confidence")
    except Exception as error:
        result.update(
            status="FAILED", error_code="LOCAL_PROCESSING_ERROR", diagnostic=str(error)
        )
    finally:
        timings["elapsed_ms"] = (perf_counter() - start) * 1000
        result["ocr_timing"] = {
            key: round(value, 3) if key.endswith("_ms") else value
            for key, value in timings.items()
        }
    return result, raw
