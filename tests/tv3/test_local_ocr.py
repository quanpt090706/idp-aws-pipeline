import json

import pymupdf

from scripts.local_ocr import pipeline
from scripts.local_ocr import layout
from scripts.local_ocr.benchmark import score
from scripts.local_ocr.extract import money_rows, transcript
from scripts.local_ocr.layout import Box, Page
from scripts.local_ocr.verification import verify
from tests.tv3.test_vi_ocr_handler import VIETNAMESE, pdf_bytes


def test_pdf_text_does_not_load_ocr(monkeypatch, tmp_path):
    def unexpected_scan(page):
        raise AssertionError("Text-only PDF must not use image OCR")

    monkeypatch.setattr(pipeline.vi, "_scan_page", unexpected_scan)
    result, raw = pipeline.process_document(
        pdf_bytes(VIETNAMESE),
        "invoice.pdf",
        "INVOICE",
        "application/pdf",
        cache=tmp_path,
        verification=False,
    )
    assert result["status"] == "NEEDS_REVIEW"
    assert result["measurement"] == "PDF_TEXT"
    assert result["ocr_timing"]["ocr_pages"] == 0
    assert "confidence" not in result
    assert raw["page_sources"] == ["PDF_TEXT"]


def test_auto_invoice_reads_vietnamese_after_inconclusive_english(monkeypatch):
    rect = (0.1, 0.1, 0.7, 0.2)
    vietnamese = [Box("HÓA ĐƠN BÁN LẺ", rect)]
    monkeypatch.setattr(layout, "tesseract", lambda image, **options: vietnamese)
    monkeypatch.setattr(layout, "vietocr", lambda image: vietnamese)
    timings = {"language_probe_ms": 0, "local_vietocr_ms": 0}
    page = layout.Document._read_auto_invoice_image(1, None, [Box("HOA", rect)], timings)
    assert (page.engine, page.language, page.boxes) == ("VIETOCR", "vi", vietnamese)


def test_auto_invoice_keeps_evident_english_on_first_pass(monkeypatch):
    def no_second_pass(*args, **kwargs):
        raise AssertionError("The heading already identifies an English invoice")

    monkeypatch.setattr(layout, "tesseract", no_second_pass)
    monkeypatch.setattr(layout, "vietocr", no_second_pass)
    boxes = [Box("INVOICE", (0.1, 0.1, 0.7, 0.2))]
    page = layout.Document._read_auto_invoice_image(1, None, boxes, {})
    assert (page.engine, page.language, page.boxes) == ("TESSERACT", "en", boxes)


def test_replay_uses_exact_document_bytes_and_analysis_type(tmp_path):
    content = pdf_bytes("Transcript with several clearly visible words")
    path = pipeline.cache_path(tmp_path, pipeline.sha256(content), "TRANSCRIPT")
    path.write_text(
        json.dumps(
            {
                "sha256": pipeline.sha256(content),
                "document_type": "TRANSCRIPT",
                "job_status": "PARTIAL_SUCCESS",
                "raw": {"Blocks": [], "AnalyzeDocumentModelVersion": "test-fixture"},
            }
        )
    )
    result, raw = pipeline.process_document(
        content,
        "renamed.pdf",
        "TRANSCRIPT",
        "application/pdf",
        cache=tmp_path,
    )
    assert result["measurement"] == "TEXTRACT_REPLAY"
    assert result["textract_model_version"] == "test-fixture"
    assert result["status"] == "NEEDS_REVIEW"
    assert "TEXTRACT_PARTIAL_SUCCESS" in {
        warning["code"] for warning in result["warnings"]
    }
    assert raw["Blocks"] == []

    fresh, fresh_raw = pipeline.process_document(
        content, "renamed.pdf", "TRANSCRIPT", "application/pdf",
        cache=None, verification=False,
    )
    assert fresh["measurement"] == "PDF_TEXT"
    assert "Blocks" not in fresh_raw

    changed = pdf_bytes("Different transcript with several words")
    result, raw = pipeline.process_document(
        changed,
        "renamed.pdf",
        "TRANSCRIPT",
        "application/pdf",
        cache=tmp_path,
        verification=False,
    )
    assert result["measurement"] == "PDF_TEXT"
    assert result["ocr_source"] == "PDF local"
    assert raw["page_sources"] == ["PDF_TEXT"]


def test_replay_refuses_incomplete_capture(tmp_path):
    content = pdf_bytes("Transcript")
    digest = pipeline.sha256(content)
    pipeline.cache_path(tmp_path, digest, "TRANSCRIPT").write_text(
        json.dumps(
            {
                "sha256": digest,
                "document_type": "TRANSCRIPT",
                "job_status": "SUCCEEDED",
                "raw": {"Blocks": [], "NextToken": "missing_page"},
            }
        )
    )
    result, raw = pipeline.process_document(
        content,
        "transcript.pdf",
        "TRANSCRIPT",
        "application/pdf",
        cache=tmp_path,
    )
    assert result["status"] == "FAILED"
    assert result["error_code"] == "LOCAL_PROCESSING_ERROR"
    assert raw is None


def test_rejects_encrypted_pdf(tmp_path):
    with pymupdf.open() as pdf:
        pdf.new_page()
        content = pdf.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="test", owner_pw="owner"
        )
    result, raw = pipeline.process_document(
        content,
        "report.pdf",
        "TRANSCRIPT",
        "application/pdf",
        cache=tmp_path,
    )
    assert result["status"] == "REJECTED"
    assert result["reject_reason"] == "PDF_ENCRYPTED"
    assert raw is None


def test_benchmark_scores_api_subjects_and_distinguishes_absent_fields():
    reference = {
        "term": "Fall 2024",
        "courses": [{"code": "CS101", "score": 9, "credits": None}],
    }
    extracted = {"subjects": [{"code": "CS101", "score": 9, "credits": None}]}
    assert {
        check["field"]: check["verdict"] for check in score(reference, extracted)
    } == {
        "term": "missing",
        "courses[0].code": "correct",
        "courses[0].score": "correct",
        "courses[0].credits": "absent",
    }


def test_transcript_filters_security_text_and_grade_key(tmp_path):
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((45, 72), "SAMPLE COLLEGE " * 6, color=(1, 1, 1))
        for y, cells in (
            (72, [(45, "Name"), (245, "Student ID")]),
            (90, [(45, "Taylor Example"), (245, "00123456")]),
            (125, [(45, "SUBJ NO."), (135, "COURSE TITLE"),
                   (345, "CRED"), (398, "GRD"), (450, "PTS")]),
            (141, [(45, "BIO 101"), (135, "General Biology"),
                   (345, "3.00"), (400, "A"), (450, "12.00")]),
            (160, [(45, "Ehrs: 3.00 GPA: 4.00")]),
        ):
            for x, text in cells:
                page.insert_text((x, y), text)
        legend = pdf.new_page()
        legend.insert_text((45, 72), "Key to the Academic Transcript")
        legend.insert_text((45, 105), "Course Title      Grade      Credit")
        legend.insert_text((45, 122), "General Education      A      4.00")
        content = pdf.tobytes()
    result, raw = pipeline.process_document(
        content, "transcript.pdf", "TRANSCRIPT", "application/pdf",
        cache=tmp_path, verification=False,
    )
    extracted = result["extracted"]
    assert extracted["student_id"] == "00123456"
    assert extracted["student_name"] == "Taylor Example"
    assert extracted["gpa"] == 4.0
    subject, = extracted["subjects"]
    assert (subject["code"], subject["credits"], subject["letter_grade"]) == ("BIO 101", 3, "A")
    assert all(box["text"] != "SAMPLE" for box in raw["layout_pages"][0]["boxes"])


def test_benchmark_matches_same_course_code_with_the_course_title():
    first = {"code": "BIO101", "name": "Cell Biology", "score": 90}
    second = {"code": "BIO101", "name": "Biology Lab", "score": 85}
    assert all(
        item["verdict"] == "correct"
        for item in score({"courses": [first, second]}, {"subjects": [second, first]})
    )


def test_staggered_tables_keep_both_lanes_and_use_final_grade():
    def row(y, cells):
        return [Box(text, (x, y, x + 0.04, y + 0.015), 98) for x, text in cells]

    page = Page(1, "PDF_TEXT", "en", [
        *row(0.20, [(0.05, "Code"), (0.14, "Course Title"), (0.34, "Credits"), (0.42, "Grade")]),
        *row(0.26, [(0.05, "BIO101"), (0.14, "Biology"), (0.34, "3"), (0.42, "B")]),
        *row(0.30, [(0.54, "Code"), (0.63, "Course Title"), (0.83, "Midterm"), (0.93, "Final Grade")]),
        *row(0.36, [(0.05, "BIO102"), (0.14, "Ecology"), (0.34, "4"), (0.42, "A"),
                     (0.54, "MAT201"), (0.63, "Algebra"), (0.83, "71"), (0.93, "92")]),
    ])
    result, records, _ = transcript([page])
    assert [(s["code"], s["letter_grade"], s["score"]) for s in result["extracted"]["subjects"]] == [
        ("BIO101", "B", None), ("BIO102", "A", None), ("MAT201", None, 92),
    ]
    assert records[1]["rect"][2] < records[2]["rect"][0]


def test_subject_rows_use_final_column_and_keep_letter_grades():
    def row(y, values):
        return [Box(value, (x, y, x + 0.09, y + 0.02), 98) for x, value in values]

    page = Page(
        2,
        "PDF_TEXT",
        "en",
        [
            *row(
                0.2,
                [
                    (0.03, "Course code"),
                    (0.17, "Course title"),
                    (0.42, "Credits"),
                    (0.53, "Midterm"),
                    (0.66, "Final score"),
                    (0.83, "Letter grade"),
                ],
            ),
            *row(
                0.26,
                [
                    (0.03, "CS101"),
                    (0.17, "Mathematics"),
                    (0.42, "3"),
                    (0.53, "7"),
                    (0.66, "9"),
                    (0.83, "A-"),
                ],
            ),
            *row(
                0.32,
                [
                    (0.03, "CS102"),
                    (0.17, "Physics"),
                    (0.42, "4"),
                    (0.53, "8"),
                    (0.66, "A"),
                ],
            ),
        ],
    )
    result, positions, _ = transcript([page])
    first, second = result["extracted"]["subjects"]
    assert (first["code"], first["credits"], first["score"], first["letter_grade"]) == (
        "CS101",
        3,
        9,
        "A-",
    )
    assert second["score"] is None and second["letter_grade"] == "A"
    assert positions[0]["page"] == 2
    assert [o["value"] for o in positions[0]["options"]] == [7, 9, "A-"]


def test_reread_invoice_warns_by_default_and_applies_only_corroborated_total(
    monkeypatch,
):
    def scan(*lines):
        return Page(
            1,
            "PDF_TEXT",
            "en",
            [
                Box(text, (0.15, 0.55 + i * 0.05, 0.85, 0.58 + i * 0.05), 98)
                for i, text in enumerate(lines)
            ],
        )

    primary = scan(
        "Subtotal 200.00", "Tax 25.00", "Balance due 275.00", "Grand Total 225.00"
    )
    secondary = scan("Grand Total 225.00")
    secondary.engine = "TESSERACT"
    monkeypatch.setattr(
        "scripts.local_ocr.verification._reread", lambda *_: ([secondary], None)
    )
    result = {"extracted": {"total_amount": 275, "currency": "USD"}, "warnings": []}
    audit = verify(None, [primary], result, "INVOICE", money_rows([primary]))
    assert audit["before"]["total_amount"] == audit["after"]["total_amount"] == 275
    assert audit["records"][0]["reread"] == 225
    assert audit["records"][0]["page"] == 1
    assert audit["records"][0]["outcome"] == "review_required"
    audit = verify(
        None, [primary], result, "INVOICE", money_rows([primary]), apply=True
    )
    assert audit["before"]["total_amount"] == 275
    assert audit["after"]["total_amount"] == 225


def test_same_engine_reread_is_not_confirmation(monkeypatch):
    def rows(*lines):
        return Page(
            1,
            "TESSERACT",
            "en",
            [
                Box(text, (0.10, 0.5 + i * 0.05, 0.8, 0.53 + i * 0.05), 80)
                for i, text in enumerate(lines)
            ],
        )

    primary = rows("Subtotal 200.00", "Tax 25.00", "Grand Total 275.00")
    assert money_rows([primary])[-1]["values"][0]["amount"] == 275
    secondary = rows("Grand Total 225.00")
    monkeypatch.setattr(
        "scripts.local_ocr.verification._reread", lambda *_: ([secondary], None)
    )
    result = {"extracted": {"total_amount": 275, "currency": "USD"}, "warnings": []}
    audit = verify(
        None, [primary], result, "INVOICE", money_rows([primary]), apply=True
    )
    assert audit["after"]["total_amount"] == 275
