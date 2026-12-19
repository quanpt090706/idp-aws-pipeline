"""Document API contract and ownership tests without a live AWS account."""

import base64
import importlib.util
import json
from pathlib import Path

import boto3
import pytest
from moto import mock_aws


SPEC = importlib.util.spec_from_file_location(
    "tv1_document_api", Path(__file__).resolve().parents[2] / "lambdas/document-api/handler.py"
)
api = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(api)


def event(method, path, user="user-1", body=None, query=None, doc_id=None):
    result = {
        "requestContext": {
            "http": {"method": method},
            "authorizer": {"jwt": {"claims": {"sub": user}}},
        },
        "rawPath": path,
        "queryStringParameters": query,
        "pathParameters": {"document_id": doc_id} if doc_id else None,
    }
    if body is not None:
        result["body"] = json.dumps(body)
    return result


def call(request):
    response = api.lambda_handler(request, None)
    return response["statusCode"], json.loads(response["body"])


@pytest.fixture
def aws(monkeypatch):
    with mock_aws():
        monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
        monkeypatch.setenv("DOCUMENTS_TABLE", "documents")
        monkeypatch.setenv("UPLOAD_BUCKET", "test-upload")
        ddb = boto3.resource("dynamodb", region_name="us-east-1")
        table = ddb.create_table(
            TableName="documents",
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
                {"AttributeName": "created_at", "AttributeType": "S"},
            ],
            GlobalSecondaryIndexes=[{
                "IndexName": "GSI-user-created",
                "KeySchema": [
                    {"AttributeName": "PK", "KeyType": "HASH"},
                    {"AttributeName": "created_at", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }],
            BillingMode="PAY_PER_REQUEST",
        )
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="test-upload")
        yield table


def create(user="user-1", filename="hóa đơn.pdf", doc_type="INVOICE"):
    return call(event("POST", "/documents", user, {
        "file_name": filename,
        "content_type": "application/pdf",
        "document_type": doc_type,
    }))


def test_create_record_before_upload_and_sign_unique_put(aws):
    status, body = create()
    assert status == 201
    doc = body["document"]
    assert doc["status"] == "UPLOAD_PENDING"
    assert body["upload_headers"] == {
        "Content-Type": "application/pdf", "If-None-Match": "*"
    }
    assert body["expires_in"] == 900
    item = aws.get_item(Key={"PK": "USER#user-1", "SK": f"DOC#{doc['document_id']}"})["Item"]
    assert item["s3_key"] == f"uploads/user-1/{doc['document_id']}/hóa đơn.pdf"
    assert item["document_type"] == "INVOICE"
    assert "upload_url" in body and "X-Amz-Signature" in body["upload_url"]
    second = create()[1]["document"]["document_id"]
    assert second != doc["document_id"]


def test_presigned_url_uses_regional_endpoint(aws, monkeypatch):
    """Endpoint toàn cầu trả 307 và làm browser chặn CORS khi upload."""
    monkeypatch.setenv("AWS_REGION", "ap-southeast-1")
    url = create()[1]["upload_url"]
    assert "test-upload.s3.ap-southeast-1.amazonaws.com/" in url
    assert "test-upload.s3.amazonaws.com/" not in url


@pytest.mark.parametrize("filename,doc_type,content_type,code", [
    ("../a.pdf", "INVOICE", "application/pdf", "INVALID_FILE_NAME"),
    ("a\\b.pdf", "INVOICE", "application/pdf", "INVALID_FILE_NAME"),
    ("a\npdf.pdf", "INVOICE", "application/pdf", "INVALID_FILE_NAME"),
    ("a.exe", "INVOICE", "application/pdf", "UNSUPPORTED_FILE_TYPE"),
    ("a.pdf", "OTHER", "application/pdf", "INVALID_DOCUMENT_TYPE"),
    ("a.pdf", "INVOICE", "image/png", "UNSUPPORTED_FILE_TYPE"),
    ("😀" * 250 + ".pdf", "INVOICE", "application/pdf", "INVALID_FILE_NAME"),
])
def test_reject_bad_upload_input(aws, filename, doc_type, content_type, code):
    status, body = call(event("POST", "/documents", body={
        "file_name": filename, "document_type": doc_type, "content_type": content_type,
    }))
    assert (status, body) == (400, {"error": code})
    assert aws.scan()["Count"] == 0


def test_no_authorizer_claim_is_rejected(aws):
    request = event("GET", "/documents")
    request["requestContext"]["authorizer"] = {}
    assert call(request) == (401, {"error": "UNAUTHORIZED"})


def test_list_is_paginated_and_scoped_to_user(aws):
    first = create()[1]["document"]["document_id"]
    second = create()[1]["document"]["document_id"]
    create(user="user-2")
    status, page = call(event("GET", "/documents", query={"limit": "1"}))
    assert status == 200
    assert len(page["documents"]) == 1
    assert page["next_cursor"]
    status, next_page = call(event("GET", "/documents", query={
        "limit": "1", "cursor": page["next_cursor"]
    }))
    assert status == 200
    assert {page["documents"][0]["document_id"], next_page["documents"][0]["document_id"]} == {first, second}
    assert call(event("GET", "/documents", user="user-2", query={
        "cursor": page["next_cursor"]
    })) == (400, {"error": "INVALID_CURSOR"})


def test_list_returns_newest_documents_first_across_pages(aws):
    for doc_id, created_at in [
        ("c", "2026-12-18T10:00:00.123456Z"),
        ("b", "2026-12-18T10:00:01.123456Z"),
        ("a", "2026-12-18T10:00:02.123456Z"),
    ]:
        aws.put_item(Item={
            "PK": "USER#user-1", "SK": f"DOC#{doc_id}",
            "document_id": doc_id, "created_at": created_at,
        })
    aws.put_item(Item={"PK": "USER#user-1", "SK": "DOC#undated", "document_id": "undated"})

    status, page = call(event("GET", "/documents", query={"limit": "2"}))
    assert status == 200
    assert [doc["document_id"] for doc in page["documents"]] == ["a", "b"]
    assert page["next_cursor"]

    status, next_page = call(event("GET", "/documents", query={
        "limit": "2", "cursor": page["next_cursor"]
    }))
    assert status == 200
    assert [doc["document_id"] for doc in next_page["documents"]] == ["c"]
    assert next_page["next_cursor"] is None


def test_empty_cursor_means_first_page(aws):
    create()
    status, page = call(event("GET", "/documents", query={"cursor": ""}))
    assert status == 200
    assert len(page["documents"]) == 1


@pytest.mark.parametrize("key", [
    {"PK": "USER#user-2", "SK": "DOC#a", "created_at": "2026-12-18T10:00:00.123456Z"},
    {"PK": "USER#user-1", "SK": "DOC#a"},
    {"PK": "USER#user-1", "SK": "DOC#a", "created_at": ""},
    {"PK": "USER#user-1", "SK": "DOC#a", "created_at": 123},
    {"PK": "USER#user-1", "SK": "DOC#a", "created_at": "a" * 65},
])
def test_reject_invalid_list_cursor_keys(aws, key):
    cursor = base64.urlsafe_b64encode(json.dumps(key).encode()).decode().rstrip("=")
    assert call(event("GET", "/documents", query={"cursor": cursor})) == (
        400, {"error": "INVALID_CURSOR"}
    )


def test_detail_ownership_and_result_serialization(aws):
    doc_id = create()[1]["document"]["document_id"]
    aws.update_item(
        Key={"PK": "USER#user-1", "SK": f"DOC#{doc_id}"},
        UpdateExpression="SET #s=:s, confidence=:c, extracted=:e, warnings=:w",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":s": "SUCCEEDED", ":c": api.Decimal("96.5"),
            ":e": {"total_amount": api.Decimal("450000")}, ":w": [],
        },
    )
    status, body = call(event("GET", f"/documents/{doc_id}", doc_id=doc_id))
    assert status == 200
    assert body["document"]["confidence"] == 96.5
    assert body["document"]["extracted"]["total_amount"] == 450000
    assert "s3_key" not in body["document"]
    assert call(event("GET", f"/documents/{doc_id}", user="user-2", doc_id=doc_id)) == (
        404, {"error": "NOT_FOUND"}
    )


@pytest.mark.parametrize("double_encoded", [False, True])
def test_detail_normalises_tv4_json_strings_without_expanding_list(aws, double_encoded):
    doc_id = create()[1]["document"]["document_id"]
    extracted = json.dumps({"vendor_name": "Demo"})
    if double_encoded:
        extracted = json.dumps(extracted)
    aws.update_item(
        Key={"PK": "USER#user-1", "SK": f"DOC#{doc_id}"},
        UpdateExpression="SET #s=:s, extracted=:e, warnings=:w",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":s": "NEEDS_REVIEW",
            ":e": extracted,
            ":w": json.dumps([{"code": "LOW_CONFIDENCE", "message": "Kiểm tra tổng tiền"}]),
        },
    )
    detail = call(event("GET", f"/documents/{doc_id}", doc_id=doc_id))[1]["document"]
    assert detail["extracted"] == {"vendor_name": "Demo"}
    assert detail["warnings"][0]["code"] == "LOW_CONFIDENCE"
    listing = call(event("GET", "/documents"))[1]["documents"][0]
    assert "extracted" not in listing and "warnings" not in listing


def test_bad_json_limit_and_cursor(aws):
    request = event("POST", "/documents")
    request["body"] = "{"
    assert call(request) == (400, {"error": "INVALID_JSON"})
    assert call(event("GET", "/documents", query={"limit": "101"})) == (
        400, {"error": "INVALID_LIMIT"}
    )
    assert call(event("GET", "/documents", query={"cursor": "!!!"})) == (
        400, {"error": "INVALID_CURSOR"}
    )


@pytest.mark.parametrize("options,language,order", [
    ({}, "AUTO", "AUTO"),
    ({"language": "vi"}, "vi", "AUTO"),
    ({"date_order": "YMD"}, "AUTO", "YMD"),
    ({"language": "en", "date_order": "DMY"}, "en", "DMY"),
    ({"language": "vi", "date_order": "MDY"}, "vi", "MDY"),
])
def test_upload_hints_are_independent(aws, options, language, order):
    status, body = call(event("POST", "/documents", body={
        "file_name": "a.pdf", "document_type": "INVOICE", "content_type": "application/pdf",
        **options,
    }))
    assert status == 201
    doc = body["document"]
    key = {"PK": "USER#user-1", "SK": f"DOC#{doc['document_id']}"}
    for row in (doc, aws.get_item(Key=key)["Item"]):
        assert (row["requested_language"], row["requested_date_order"]) == (language, order)


@pytest.mark.parametrize("options,error", [
    ({"language": "fr"}, "INVALID_LANGUAGE"),
    ({"language": None}, "INVALID_LANGUAGE"),
    ({"language": ["vi"]}, "INVALID_LANGUAGE"),
    ({"date_order": ""}, "INVALID_DATE_ORDER"),
    ({"date_order": "MDY "}, "INVALID_DATE_ORDER"),
    ({"date_order": {}}, "INVALID_DATE_ORDER"),
    ({"user_id": "another-user", "language": "vi"}, "INVALID_INPUT"),
    ({"effective_language": "vi"}, "INVALID_INPUT"),
])
def test_reject_untrusted_upload_options(aws, options, error):
    response = call(event("POST", "/documents", body={
        "file_name": "a.pdf", "document_type": "INVOICE", "content_type": "application/pdf",
        **options,
    }))
    assert response == (400, {"error": error})
    assert aws.scan()["Count"] == 0


def processed(table, status="NEEDS_REVIEW", kind="INVOICE"):
    doc_id = create(doc_type=kind)[1]["document"]["document_id"]
    fixture = Path(__file__).resolve().parents[1] / "fixtures/expected" / f"{kind.lower()}.json"
    data = json.loads(fixture.read_text(encoding="utf-8"))["extracted"]
    table.update_item(
        Key={"PK": "USER#user-1", "SK": f"DOC#{doc_id}"},
        UpdateExpression="SET #s=:s, extracted=:e, warnings=:w",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":s": status, ":e": json.dumps(data), ":w": json.dumps([{"code": "LOW_CONFIDENCE"}]),
        },
    )
    for row in data.get("items", data.get("subjects", [])):
        row.pop("confidence")
    return doc_id, data


def confirm(doc_id, data, version=0, user="user-1"):
    return call(event("POST", f"/documents/{doc_id}/confirm", user=user, doc_id=doc_id,
                      body={"confirmed": data, "review_version": version}))


@pytest.mark.parametrize("status", ["SUCCEEDED", "NEEDS_REVIEW"])
def test_confirm_invoice_preserves_ocr_and_prevents_stale_edits(aws, status):
    doc_id, data = processed(aws, status)
    data["vendor_name"] = "Nhà cung cấp"
    data["invoice_date"] = "2024-02-29"
    code, result = confirm(doc_id, data)
    assert code == 200
    doc = result["document"]
    assert doc["status"] == status and doc["confirmed"] == data
    assert doc["extracted"]["vendor_name"] == "Cua hang Demo"
    assert doc["warnings"] == [{"code": "LOW_CONFIDENCE"}]
    assert doc["review_version"] == 1 and doc["confirmed_by"] == "user-1" and doc["confirmed_at"]
    data["vendor_name"] = "Updated"
    assert confirm(doc_id, data) == (409, {"error": "STALE_REVIEW"})
    assert confirm(doc_id, data, 1)[1]["document"]["review_version"] == 2
    detail = call(event("GET", f"/documents/{doc_id}", doc_id=doc_id))[1]["document"]
    assert detail["confirmed"] == data and detail["extracted"] == doc["extracted"]
    listing = call(event("GET", "/documents"))[1]["documents"][0]
    assert listing["confirmed_at"] and "confirmed" not in listing and "confirmed_by" not in listing


def test_owner_only_original_and_confirmation(aws):
    doc_id, data = processed(aws)
    path = f"/documents/{doc_id}/original"
    assert call(event("GET", path, user="other", doc_id=doc_id))[0] == 404
    assert confirm(doc_id, data, user="other")[0] == 404
    code, response = call(event("GET", path, doc_id=doc_id))
    assert code == 200 and response["expires_in"] == 300
    assert f"/uploads/user-1/{doc_id}/" in response["url"]
    assert "X-Amz-Signature" in response["url"]
    aws.update_item(Key={"PK": "USER#user-1", "SK": f"DOC#{doc_id}"},
                    UpdateExpression="SET s3_key=:k", ExpressionAttributeValues={":k": "uploads/other/file"})
    assert call(event("GET", path, doc_id=doc_id))[0] == 404


@pytest.mark.parametrize("status", ["UPLOAD_PENDING", "PROCESSING", "FAILED", "REJECTED"])
def test_cannot_view_or_confirm_unprocessed_documents(aws, status):
    doc_id, data = processed(aws, status)
    assert confirm(doc_id, data)[0] == 409
    assert call(event("GET", f"/documents/{doc_id}/original", doc_id=doc_id))[0] == 409


def test_invalid_confirmations_are_not_saved(aws):
    doc_id, data = processed(aws)
    for patch in [
        {"invoice_date": "2025-02-29"}, {"invoice_date": "03/04/2025"}, {"vendor_name": "   "},
        {"currency": "invalid"}, {"total_amount": True}, {"total_amount": -1}, {"total_amount": 1.2},
        {"subtotal": "420000"}, {"tax_amount": float("nan")}, {"items": [{}]}, {"items": [None]},
        {"confirmed_by": "fake"}, {"status": "SUCCEEDED"}, {"items": [dict(data["items"][0], quantity=1)]},
    ]:
        code, result = confirm(doc_id, {**data, **patch})
        assert code == 400 and result["issues"], patch
    assert confirm(doc_id, data, version=False)[0] == 400
    assert "confirmed" not in call(event("GET", f"/documents/{doc_id}", doc_id=doc_id))[1]["document"]


def test_transcript_review(aws):
    doc_id, data = processed(aws, kind="TRANSCRIPT")
    assert confirm(doc_id, {**data, "subjects": []})[0] == 400
    data["subjects"][0]["score"] = 8.75
    assert confirm(doc_id, data)[1]["document"]["confirmed"] == data


def test_created_at_is_fixed_width_even_at_whole_second(monkeypatch):
    from datetime import datetime, timezone

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 18, 10, 0, 0, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(api, "datetime", Clock)
    assert api._utc_now() == "2026-12-18T10:00:00.000000Z"
    # So sánh chuỗi phải giữ đúng thứ tự thời gian để GSI-user-created sắp đúng.
    assert api._utc_now() < "2026-12-18T10:00:00.123456Z"
