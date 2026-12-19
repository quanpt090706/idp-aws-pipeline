"""In-memory coverage for benchmark tooling without loading OCR models."""

import hashlib
from types import SimpleNamespace

import pymupdf
import pytest

from lambdas.parse.parsers.inspection import inspect_document, ocr_text
from scripts.ocr_benchmark import container_smoke
from scripts.ocr_benchmark.comparison_report import compare_runs
from scripts.ocr_benchmark.evaluate_parser import format_scores, score_run


def manifest_rows(per_group):
    rows = []
    for layout in ("vat", "retail", "service", "receipt"):
        for quality in ("clean", "scan", "degraded"):
            for i in range(per_group):
                key = f"{layout}-{quality}-{i}"
                rows.append({"id": key, "layout": layout, "quality": quality,
                             "pdf": f"{key}.pdf", "image": f"{key}.png"})
    return rows


@pytest.mark.parametrize("per_group", [1, 4])
def test_select_samples_from_manifest_fields(per_group):
    selected = container_smoke.select_samples(list(reversed(manifest_rows(per_group))))
    suffix = per_group - 1
    assert [(row["id"], input_type, path) for row, input_type, path in selected] == [
        (f"vat-clean-{suffix}", "pdf", f"vat-clean-{suffix}.pdf"),
        (f"retail-clean-{suffix}", "scan", f"retail-clean-{suffix}.png"),
        (f"service-clean-{suffix}", "pdf", f"service-clean-{suffix}.pdf"),
        (f"receipt-clean-{suffix}", "image", f"receipt-clean-{suffix}.png"),
    ]


def test_select_samples_reports_unavailable_input():
    rows = manifest_rows(1)
    del next(row for row in rows if row["id"] == "retail-clean-0")["image"]
    with pytest.raises(ValueError, match="retail/clean/scan"):
        container_smoke.select_samples(rows)


def test_scan_input_has_stable_bytes():
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 12, 12), False)
    pixmap.clear_with(255)
    path = SimpleNamespace(read_bytes=lambda: pixmap.tobytes("png"))
    blob, content_type = container_smoke.load_input(path, "scan")
    assert (blob, content_type) == container_smoke.load_input(path, "scan")
    assert content_type == "application/pdf"
    with pymupdf.open(stream=blob, filetype="pdf") as pdf:
        assert pdf[0].get_images()


def run(build_id, factor=1):
    return {
        "build_id": build_id,
        "samples": {
            key: {
                "input_sha256": hashlib.sha256(key.encode()).hexdigest(),
                "first_call": {"import_ms": 5 * factor, "model_load_ms": 20 * factor,
                               "recognition_ms": 10 * factor, "total_ms": 40 * factor},
                "warm_ms": [warm * factor, (warm + 2) * factor, (warm + 4) * factor],
            }
            for key, warm in (("a", 2), ("b", 6))
        },
    }


def test_compare_runs_reports_sample_and_median_deltas():
    report = compare_runs(run("old"), run("new", factor=0.5))
    assert "| a | 40.00 | 20.00 | -20.00 | -50.00% | 4.00 | 2.00 | -2.00 | -50.00% |" in report
    assert "| Median | 40.00 | 20.00 | -20.00 | -50.00% | 6.00 | 3.00 | -3.00 | -50.00% |" in report


def test_compare_runs_rejects_changed_bytes_for_same_id():
    after = run("new")
    after["samples"]["a"]["input_sha256"] = hashlib.sha256(b"changed").hexdigest()
    with pytest.raises(ValueError, match="changed input SHA-256: a"):
        compare_runs(run("old"), after)


def test_compare_runs_lists_missing_sample():
    after = run("new")
    after["samples"].pop("b")
    with pytest.raises(ValueError, match="missing from after: b"):
        compare_runs(run("old"), after)


def test_compare_runs_rejects_reordered_ids():
    after = run("new")
    after["samples"] = dict(reversed(list(after["samples"].items())))
    with pytest.raises(ValueError, match="sample order differs"):
        compare_runs(run("old"), after)


def page(*lines):
    return [
        {"text": text, "confidence": 0.99,
         "polygon": [[0, y], [300, y], [300, y + 10], [0, y + 10]]}
        for y, text in zip(range(0, 20 * len(lines), 20), lines)
    ]


@pytest.mark.parametrize("instrumented", [False, True])
def test_measure_sample_uses_handler_timings_or_measures_fallback(monkeypatch, instrumented):
    from lambdas import vi_ocr

    raw = {"engine": "VIETOCR", "pages": [
        page("Hóa đơn", "Công ty Ánh Dương", "Ngày lập: 25/04/2025", "Tổng tiền: 150.000 VND"),
    ]}
    signals = inspect_document(ocr_text(raw))
    sample = {"id": "invoice", "fields": {
        "vendor_name": "Công ty Ánh Dương", "invoice_date": "2025-04-25",
        "total_amount": 150000, "currency": "VND",
    }}
    blob = b"same image bytes on every call"
    monkeypatch.setattr(container_smoke, "load_input", lambda *_: (blob, "image/png"))
    engine = SimpleNamespace(make_reader=lambda: None)
    calls = []

    def read_invoice(content, content_type, requested):
        calls.append((content, content_type, requested))
        if instrumented:
            handler._TIMINGS.update(runtime_import_ms=7, model_load_ms=10, recognition_ms=15)
        else:
            handler._recognize(None)
        return raw, signals

    handler = SimpleNamespace(read_invoice=read_invoice, _recognize=lambda _: engine.make_reader())
    if instrumented:
        handler._TIMINGS = {}
        elapsed = iter([5, 40, 12, 13])
        phases = {"import_ms": 12, "model_load_ms": 10, "recognition_ms": 15}
    else:
        elapsed = iter([5, 4, 11, 40, 12, 13])
        phases = {"import_ms": 9, "model_load_ms": 11, "recognition_ms": 25}
    monkeypatch.setattr(vi_ocr, "handler", handler, raising=False)
    monkeypatch.setattr(vi_ocr, "engine", engine, raising=False)
    monkeypatch.setattr(container_smoke, "elapsed_ms", lambda _: next(elapsed))
    result = container_smoke.measure_sample(sample, "image", None, repeats=2)
    assert calls == [(blob, "image/png", "AUTO")] * 3
    assert result["input_sha256"] == hashlib.sha256(blob).hexdigest()
    assert result["first_call"] == {**phases, "total_ms": 45}
    assert result["warm_ms"] == [12, 13]
    assert result["pages"] == raw["pages"]


def test_score_run_uses_auto_date_evidence_and_separates_expected_review():
    heading = ("Hóa đơn", "Công ty Ánh Dương")
    date = "Ngày lập: 03/04/2025"
    amount = "Tổng tiền: 150.000 VND"
    evidence = "Hạn thanh toán: 25/04/2025"

    def sample(key, lines, has_date=True):
        fields = {"vendor_name": "CÔNG TY  Ánh Dương", "total_amount": 150000}
        printed = dict(fields)
        if has_date:
            fields["invoice_date"] = "2025-04-03"
            printed["invoice_date"] = "03/04/2025"
        return {"id": key, "fields": fields, "printed_fields": printed, "reference_lines": lines}

    lines = {
        "with_evidence": (*heading, date, amount, evidence),
        "ambiguous": (*heading, date, amount),
        "partial": (*heading, "Tổng tiền: 100.000 VND"),
    }
    manifest = {"samples": [sample(key, text, key != "partial") for key, text in lines.items()]}
    data = {"samples": {key: {"pages": [page(*text)]} for key, text in lines.items()}}
    scores = score_run(data, manifest)
    report = format_scores(scores)
    assert [row["id"] for row in scores["expected_review"]] == ["ambiguous"]
    assert scores["standard"][0]["AUTO"]["invoice_date"] is True
    assert scores["expected_review"][0]["AUTO"]["invoice_date"] is False
    assert scores["expected_review"][0]["Known DMY"]["invoice_date"] is True
    assert "| vendor_name | 2/2 | 2/2 |" in report
    assert "| total_amount | 1/2 | 1/2 |" in report
    assert "| invoice_date | 1/1 | 1/1 |" in report
    assert "| Joint exact match | 1/1 | 1/1 |" in report
    assert "| Joint exact match | 0/1 | 1/1 |" in report
    assert "- ambiguous — NEEDS_REVIEW" in report
