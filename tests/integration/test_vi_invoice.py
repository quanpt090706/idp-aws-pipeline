"""Use actual PDF parsing, Validate, queue, API, DynamoDB and S3 clients with Moto."""

import importlib
import json
from pathlib import Path

import boto3
import pymupdf
import pytest
from moto import mock_aws

import handler as validate
from config import Settings
from helpers import make_s3_event
from repository import DocumentRepository
from s3_event import parse_s3_event
from lambdas.notification.handler import render_email_content
from lambdas.vi_ocr import handler as vi

api = importlib.import_module("lambdas.document-api.handler")
ASL = json.loads((Path(__file__).parents[2] / "infra/step_functions/state_machine.asl.json").read_text(encoding="utf-8"))


def pdf_bytes(*pages):
    with pymupdf.open() as pdf:
        for text in pages:
            page = pdf.new_page()
            if text is None:
                page.insert_image(page.rect, pixmap=pdf[0].get_pixmap())
            else:
                page.insert_text((72, 72), text)
        return pdf.tobytes()


INVOICE = "HOA DON\nDon vi ban: Demo\nNgay lap: 03/04/2025\nTong tien: 250.000 VND"
ENGLISH = "Invoice\nVendor: Example Inc\nInvoice date 04/25/2025\nTotal: $100"


def test_text_pdf_and_mixed_pages(monkeypatch):
    calls = []
    monkeypatch.setattr(vi, "_scan_page", lambda page: calls.append(page.number) or [])
    assert vi.read_invoice(pdf_bytes(ENGLISH), "application/pdf", "vi") is None
    raw, signals = vi.read_invoice(pdf_bytes(INVOICE, None), "application/pdf", "AUTO")
    assert calls == [1] and signals.language == "vi"
    assert raw["page_sources"] == ["PDF_TEXT", "VIETOCR"]
    assert raw["engine"] == "PDF_TEXT+VIETOCR"


def test_scan_with_english_content_returns_to_textract(monkeypatch):
    monkeypatch.setattr(vi, "_scan_page", lambda page: [{"text": ENGLISH}])
    assert vi.read_invoice(pdf_bytes("Page 1"), "application/pdf", "vi") is None


def request(method, path, doc_id=None, body=None, user="owner"):
    response = api.lambda_handler({
        "rawPath": path, "pathParameters": {"document_id": doc_id},
        "body": json.dumps(body), "requestContext": {
            "http": {"method": method}, "authorizer": {"jwt": {"claims": {"sub": user}}},
        },
    }, None)
    return response["statusCode"], json.loads(response["body"])


@pytest.mark.integration
@pytest.mark.parametrize("options", [{}, {"language": "en", "date_order": "MDY"}])
@mock_aws
def test_upload_to_review(monkeypatch, options):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("UPLOAD_BUCKET", "invoice-input")
    monkeypatch.setenv("S3_RESULTS_BUCKET", "invoice-output")
    monkeypatch.setenv("DOCUMENTS_TABLE", "documents")
    s3 = boto3.client("s3")
    for bucket in ("invoice-input", "invoice-output"):
        s3.create_bucket(Bucket=bucket)
    table = boto3.resource("dynamodb").create_table(
        TableName="documents", BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": key, "AttributeType": "S"} for key in ("PK", "SK")],
    )
    sqs = boto3.client("sqs")
    url = sqs.create_queue(QueueName="invoices")["QueueUrl"]
    code, created = request("POST", "/documents", body={
        "file_name": "demo.pdf", "document_type": "INVOICE", "content_type": "application/pdf", **options,
    })
    assert code == 201
    doc_id = created["document"]["document_id"]
    key = f"uploads/owner/{doc_id}/demo.pdf"
    blob = pdf_bytes(INVOICE)
    uploaded = s3.put_object(Bucket="invoice-input", Key=key, Body=blob, ContentType="application/pdf")
    event = make_s3_event("invoice-input", key, len(blob), etag=uploaded["ETag"].strip('"'))
    deps = validate.Dependencies(Settings("documents", url, upload_bucket="invoice-input", queue_delay_seconds=0),
                                 s3, sqs, DocumentRepository(table))
    assert validate.process_object(parse_s3_event(event)[0], deps, "test") == "QUEUED"
    message = json.loads(sqs.receive_message(QueueUrl=url)["Messages"][0]["Body"])
    pk = {"PK": "USER#owner", "SK": f"DOC#{doc_id}"}
    table.update_item(
        Key=pk, UpdateExpression="SET #s=:s, sfn_execution_id=:exec",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "PROCESSING", ":exec": "execution-1"},
    )
    with pytest.raises(ValueError, match="workflow"):
        vi.process({"document": message, "execution_id": "stale"})
    result = vi.lambda_handler({"document": message, "execution_id": "execution-1"}, None)
    assert result["route"] == "PDF_TEXT" and result["status"] == "NEEDS_REVIEW"
    assert "pages" not in result
    assert result["extracted"]["vendor_name"] == "Demo"
    assert result["extracted"]["total_amount"] == 250000
    assert result["extracted"]["invoice_date"] is None
    codes = {w["code"] for w in result["warnings"]}
    assert "AMBIGUOUS_DATE" in codes and "PDF_TEXT_UNSCORED" in codes
    assert ("LANGUAGE_MISMATCH" in codes) == bool(options)
    raw = s3.get_object(Bucket="invoice-output", Key=result["s3_result_key"])["Body"].read()
    assert json.loads(raw)["pages"][0][0]["text"] == "HOA DON"
    # Execute the actual ASL review update expression against Moto.
    params = ASL["States"]["UpdateStatusNeedsReview"]["Parameters"]
    table.update_item(
        Key=pk, UpdateExpression=params["UpdateExpression"], ConditionExpression=params["ConditionExpression"],
        ExpressionAttributeNames=params["ExpressionAttributeNames"], ExpressionAttributeValues={
            ":processing": "PROCESSING", ":exec_id": "execution-1", ":needs_review": result["status"],
            ":result_key": result["s3_result_key"], ":extracted": json.dumps(result["extracted"]),
            ":warnings": json.dumps(result["warnings"]), ":confidence": 0, ":now": "2026-12-18T00:00:00Z",
        },
    )
    email = render_email_content({**message, "ocr_result": result})
    assert "NEEDS_REVIEW" in email["text"] and "0%" not in email["text"]
    path = f"/documents/{doc_id}"
    detail = request("GET", path, doc_id)[1]["document"]
    assert detail["ocr_engine"] == "PDF_TEXT" and "confidence" not in detail
    corrected = dict(detail["extracted"], invoice_date="2025-04-03")
    body = {"confirmed": corrected, "review_version": 0}
    assert request("POST", path + "/confirm", doc_id, body, "other")[0] == 404
    assert request("POST", path + "/confirm", doc_id, body)[0] == 200
    saved = request("GET", path, doc_id)[1]["document"]
    assert saved["confirmed"] == corrected
    assert saved["extracted"] == detail["extracted"]
