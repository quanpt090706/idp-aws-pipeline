"""Exercise VietOCR routing and timings without loading the OCR runtimes."""

import importlib.util
import io
import json
import sys
from functools import lru_cache
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pymupdf
from PIL import Image

from lambdas import vi_ocr
from lambdas.vi_ocr import handler as vi


ENGLISH = "Invoice\nVendor: Example Inc\nInvoice date 04/25/2025\nTotal: $100"
VIETNAMESE = "HOA DON\nDon vi ban: Demo\nNgay lap: 03/04/2025\nTong tien: 250.000 VND"


def pdf_bytes(*texts):
    with pymupdf.open() as pdf:
        for text in texts:
            page = pdf.new_page(width=300, height=400)
            if text:
                page.insert_text((20, 30), text)
        return pdf.tobytes()


def test_timings_and_reader_cache(monkeypatch, capsys):
    clock = count(step=0.01).__next__
    monkeypatch.setattr(vi, "time", SimpleNamespace(perf_counter=clock))
    monkeypatch.setattr(vi, "_cold_start", True)
    monkeypatch.setattr(vi, "_TIMINGS", vi._PHASE_DEFAULTS.copy())
    monkeypatch.setattr(vi, "_ocr_runtime", lru_cache(maxsize=1)(vi._ocr_runtime.__wrapped__))

    detector = Mock()
    detector.predict.return_value = [{"dt_polys": []}]
    detection = Mock(return_value=detector)
    predictor = Mock()
    dependencies = {
        "cv2": SimpleNamespace(),
        "numpy": SimpleNamespace(asarray=Mock(return_value=MagicMock()), uint8=object()),
        "paddleocr": SimpleNamespace(TextDetection=detection),
        "torch": SimpleNamespace(set_num_threads=Mock()),
        "yaml": SimpleNamespace(safe_load=lambda _: {"cnn": {}}),
        "vietocr.tool.predictor": SimpleNamespace(Predictor=predictor),
    }
    for name, module in dependencies.items():
        monkeypatch.setitem(sys.modules, name, module)

    # Load an isolated engine to exercise the actual reader cache with stubbed models.
    spec = importlib.util.spec_from_file_location("lambdas.vi_ocr.engine", Path(vi.__file__).with_name("engine.py"))
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    monkeypatch.setattr(engine, "perf_counter", clock)
    monkeypatch.setattr(engine, "MODELS", MagicMock())
    monkeypatch.setattr(engine, "preprocess", Mock())
    monkeypatch.setattr(vi_ocr, "engine", engine, raising=False)
    monkeypatch.setitem(sys.modules, spec.name, engine)

    content = pdf_bytes(None, None)

    def process(_):
        raw, _ = vi.read_invoice(content, "application/pdf", "vi")
        return {"route": raw["engine"]}

    monkeypatch.setattr(vi, "process", process)
    for index in range(2):
        request_id = f"request-{index}"
        result = vi.lambda_handler({}, SimpleNamespace(aws_request_id=request_id))
        line, = capsys.readouterr().out.splitlines()
        log = json.loads(line)
        assert log.pop("elapsed_ms") > 0
        assert "peak_rss_mib" in log
        log.pop("peak_rss_mib")
        assert log == {
            "route": "VIETOCR", "aws_request_id": request_id, "cold_start": index == 0,
            "model_cache_hit": index == 1, "model_load_ms": 10 if index == 0 else 0,
            "runtime_import_ms": 10 if index == 0 else 0, "preprocess_ms": 20,
            "recognition_ms": 80, "ocr_pages": 2, "render_ms": 20, "parse_ms": 0,
            "pdf_text_ms": 10, "detection_ms": 20, "crop_ms": 0, "transcription_ms": 0,
        }
        assert result == {"route": "VIETOCR"}

    predictor.assert_called_once()
    detection.assert_called_once()
    assert detector.predict.call_count == 4


def test_text_only_pdf_never_builds_reader(monkeypatch, capsys):
    runtime = Mock(side_effect=AssertionError("Text PDF should not load the OCR runtime"))
    monkeypatch.setattr(vi, "_ocr_runtime", runtime)

    def process(_):
        raw, _ = vi.read_invoice(pdf_bytes(VIETNAMESE), "application/pdf", "AUTO")
        return {"route": raw["engine"]}

    monkeypatch.setattr(vi, "process", process)
    assert vi.lambda_handler({}, None) == {"route": "PDF_TEXT"}
    line, = capsys.readouterr().out.splitlines()
    log = json.loads(line)
    assert log["aws_request_id"] is None
    assert log["pdf_text_ms"] >= 0
    assert {key: log[key] for key in vi._PHASE_DEFAULTS if key != "pdf_text_ms"} == {
        key: value for key, value in vi._PHASE_DEFAULTS.items() if key != "pdf_text_ms"
    }
    runtime.assert_not_called()


def test_english_native_page_does_not_skip_vietnamese_scan(monkeypatch):
    cells = [{"text": text} for text in VIETNAMESE.splitlines()]
    recognize = Mock(return_value=cells)
    monkeypatch.setattr(vi, "_recognize", recognize)

    assert vi.read_invoice(pdf_bytes(ENGLISH), "application/pdf", "AUTO") is None
    recognize.assert_not_called()
    raw, signals = vi.read_invoice(pdf_bytes(ENGLISH, None), "application/pdf", "AUTO")
    assert raw["engine"] == "PDF_TEXT+VIETOCR"
    assert raw["page_sources"] == ["PDF_TEXT", "VIETOCR"]
    assert raw["pages"][0][0]["text"] == "Invoice"
    assert raw["pages"][1] == cells
    assert signals.language == "MIXED"
    recognize.assert_called_once()


def test_full_page_image_with_five_native_header_lines_is_scanned(monkeypatch):
    image = io.BytesIO()
    Image.new("RGB", (300, 400), "white").save(image, format="PNG")
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=300, height=400)
        page.insert_image(page.rect, stream=image.getvalue())
        header = ENGLISH + "\nPayment terms: Upon receipt"
        page.insert_text((20, 20), header, fontsize=7)
        assert page.get_text().strip().splitlines() == header.splitlines()
        assert vi._text_cells(page) == []
        content = pdf.tobytes()

    recognize = Mock(return_value=[{"text": VIETNAMESE}])
    monkeypatch.setattr(vi, "_recognize", recognize)
    raw, signals = vi.read_invoice(content, "application/pdf", "AUTO")
    assert raw["engine"] == "VIETOCR"
    assert signals.language == "vi"
    recognize.assert_called_once()
