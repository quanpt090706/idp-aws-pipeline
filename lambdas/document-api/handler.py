"""Authenticated document API for API Gateway HTTP API (payload format 2.0)."""

import base64
import binascii
import json
import logging
import os
import re
import unicodedata
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

try:
    from review import validate_confirmation  # Bundled alongside handler.py in the Lambda ZIP.
except ModuleNotFoundError:
    from lambdas.parse.parsers.review import validate_confirmation

LOGGER = logging.getLogger(__name__)
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}
SUMMARY_FIELDS = (
    "document_id", "document_type", "file_name", "status", "created_at",
    "updated_at", "reject_reason", "requested_language", "requested_date_order",
    "review_version", "confirmed_at",
    "detected_language", "effective_language", "detected_document_type", "ocr_engine",
)


class RequestError(Exception):
    def __init__(self, status, code):
        self.status = status
        self.code = code


def _json_default(value):
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def _utc_now():
    """ISO-8601 UTC luôn có 6 chữ số micro giây. isoformat() bỏ phần này khi bằng 0,
    làm GSI-user-created (sắp theo chuỗi) xếp sai thứ tự."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _response(status, payload):
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(payload, ensure_ascii=False, default=_json_default),
    }


def _claims(event):
    claims = (event.get("requestContext", {}).get("authorizer", {})
              .get("jwt", {}).get("claims", {}))
    user_id = claims.get("sub")
    if not isinstance(user_id, str) or not ID_RE.fullmatch(user_id):
        raise RequestError(401, "UNAUTHORIZED")
    return user_id


def _body(event, limit=8192):
    if event.get("isBase64Encoded"):
        raise RequestError(400, "INVALID_JSON")
    raw = event.get("body") or ""
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > limit:
        raise RequestError(400, "INVALID_JSON")
    try:
        body = json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        raise RequestError(400, "INVALID_JSON") from None
    if not isinstance(body, dict):
        raise RequestError(400, "INVALID_JSON")
    return body


def _upload_input(body):
    if body.keys() - {"language", "date_order"} != {"file_name", "document_type", "content_type"}:
        raise RequestError(400, "INVALID_INPUT")
    name = body["file_name"]
    if (not isinstance(name, str) or not name or len(name) > 255
            or "/" in name or "\\" in name
            or any(unicodedata.category(char).startswith("C") for char in name)):
        raise RequestError(400, "INVALID_FILE_NAME")
    extension = os.path.splitext(name)[1].lower()
    if extension not in CONTENT_TYPES or body["content_type"] != CONTENT_TYPES[extension]:
        raise RequestError(400, "UNSUPPORTED_FILE_TYPE")
    if body["document_type"] not in ("INVOICE", "TRANSCRIPT"):
        raise RequestError(400, "INVALID_DOCUMENT_TYPE")
    language = body.get("language", "AUTO")
    order = body.get("date_order", "AUTO")
    if language not in ("AUTO", "vi", "en"):
        raise RequestError(400, "INVALID_LANGUAGE")
    if order not in ("AUTO", "DMY", "MDY", "YMD"):
        raise RequestError(400, "INVALID_DATE_ORDER")
    return name, body["document_type"], body["content_type"], language, order


def _cursor(value, user_id):
    if not value:
        return None
    if not isinstance(value, str) or len(value) > 1024:
        raise RequestError(400, "INVALID_CURSOR")
    try:
        padded = value + "=" * (-len(value) % 4)
        data = json.loads(base64.b64decode(padded, altchars=b"-_", validate=True))
    except (ValueError, RecursionError, binascii.Error):
        raise RequestError(400, "INVALID_CURSOR") from None
    if (not isinstance(data, dict) or set(data) != {"PK", "SK", "created_at"}
            or data["PK"] != f"USER#{user_id}"
            or not isinstance(data["SK"], str)
            or not data["SK"].startswith("DOC#")
            or not isinstance(data["created_at"], str)
            or not 0 < len(data["created_at"]) <= 64):
        raise RequestError(400, "INVALID_CURSOR")
    return data


def _normalise_json(value, expected_type, fallback):
    if isinstance(value, str):
        try:
            value = json.loads(value)
            if isinstance(value, str):
                value = json.loads(value)
        except ValueError:
            return fallback
    return value if isinstance(value, expected_type) else fallback


def _public(item, include_result=False):
    result = {field: item[field] for field in SUMMARY_FIELDS if field in item}
    result.setdefault("requested_language", "AUTO")
    result.setdefault("requested_date_order", "AUTO")
    if include_result:
        if "confirmed" in item:
            result["confirmed"] = _normalise_json(item["confirmed"], dict, {})
            result["confirmed_by"] = item["confirmed_by"]
        if "confidence" in item and item.get("ocr_engine") != "PDF_TEXT":
            result["confidence"] = item["confidence"]
        if "extracted" in item:
            result["extracted"] = _normalise_json(item["extracted"], dict, {})
        if "warnings" in item:
            result["warnings"] = _normalise_json(item["warnings"], list, [])
    return result


def _table():
    return boto3.resource("dynamodb").Table(os.environ["DOCUMENTS_TABLE"])


def _s3_client():
    """Tạo S3 client với endpoint theo vùng để URL ký không bị redirect 307."""
    region = (
        os.environ.get("AWS_REGION")
        or os.environ.get("AWS_DEFAULT_REGION")
        or "ap-southeast-1"
    )
    return boto3.client(
        "s3",
        region_name=region,
        endpoint_url=f"https://s3.{region}.amazonaws.com",
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "virtual"},
        ),
    )


def _create(event, user_id):
    name, doc_type, content_type, language, order = _upload_input(_body(event))
    document_id = str(uuid.uuid4())
    key = f"uploads/{user_id}/{document_id}/{name}"
    if len(key.encode("utf-8")) > 1024:
        raise RequestError(400, "INVALID_FILE_NAME")
    bucket = os.environ["UPLOAD_BUCKET"]
    params = {
        "Bucket": bucket, "Key": key, "ContentType": content_type,
        "IfNoneMatch": "*",
    }
    url = _s3_client().generate_presigned_url(
        "put_object", Params=params, ExpiresIn=900, HttpMethod="PUT"
    )
    now = _utc_now()
    item = {
        "PK": f"USER#{user_id}", "SK": f"DOC#{document_id}",
        "user_id": user_id, "document_id": document_id,
        "file_name": name, "document_type": doc_type, "s3_key": key,
        "requested_language": language, "requested_date_order": order,
        "status": "UPLOAD_PENDING", "created_at": now, "updated_at": now,
    }
    _table().put_item(
        Item=item, ConditionExpression="attribute_not_exists(PK) AND attribute_not_exists(SK)"
    )
    return _response(201, {
        "document": _public(item), "upload_url": url,
        "upload_method": "PUT",
        "upload_headers": {"Content-Type": content_type, "If-None-Match": "*"},
        "expires_in": 900,
    })


def _list(event, user_id):
    query = event.get("queryStringParameters") or {}
    try:
        limit = int(query.get("limit", "20"))
    except (ValueError, TypeError):
        raise RequestError(400, "INVALID_LIMIT") from None
    if not 1 <= limit <= 100:
        raise RequestError(400, "INVALID_LIMIT")
    params = {
        "IndexName": "GSI-user-created",
        "KeyConditionExpression": Key("PK").eq(f"USER#{user_id}"),
        "Limit": limit,
        "ScanIndexForward": False,
    }
    cursor = _cursor(query.get("cursor"), user_id)
    if cursor:
        params["ExclusiveStartKey"] = cursor
    result = _table().query(**params)
    next_key = result.get("LastEvaluatedKey")
    next_cursor = None
    if next_key:
        key = {field: next_key[field] for field in ("PK", "SK", "created_at")}
        encoded = base64.urlsafe_b64encode(json.dumps(key).encode())
        next_cursor = encoded.decode().rstrip("=")
    return _response(200, {
        "documents": [_public(item) for item in result.get("Items", [])],
        "next_cursor": next_cursor,
    })


def _owned_document(event, user_id):
    doc_id = (event.get("pathParameters") or {}).get("document_id")
    if not isinstance(doc_id, str) or not ID_RE.fullmatch(doc_id):
        raise RequestError(404, "NOT_FOUND")
    result = _table().get_item(
        Key={"PK": f"USER#{user_id}", "SK": f"DOC#{doc_id}"},
        ConsistentRead=True,
    )
    if "Item" not in result:
        raise RequestError(404, "NOT_FOUND")
    return result["Item"]


def _original(item, user_id):
    # Only validated, processed uploads are eligible for inline viewing.
    key = f"uploads/{user_id}/{item['document_id']}/{item['file_name']}"
    if item.get("s3_key") != key:
        raise RequestError(404, "NOT_FOUND")
    url = _s3_client().generate_presigned_url(
        "get_object", Params={
            "Bucket": os.environ["UPLOAD_BUCKET"], "Key": key,
            "ResponseContentDisposition": "inline", "ResponseCacheControl": "private, no-store",
        }, ExpiresIn=300,
    )
    return _response(200, {"url": url, "expires_in": 300})


def _confirm(event, item, user_id):
    body = _body(event, limit=256_000)
    version = body.get("review_version")
    if set(body) != {"review_version", "confirmed"} or type(version) is not int or version < 0:
        raise RequestError(400, "INVALID_INPUT")
    if version != item.get("review_version", 0):
        raise RequestError(409, "STALE_REVIEW")
    data = body["confirmed"]
    errors = validate_confirmation(item["document_type"], data)
    if errors:
        return _response(400, {"error": "INVALID_CONFIRMATION", "issues": errors[:30]})
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    # Reserve space for the original OCR payload (up to 240 KB) and document metadata.
    if len(encoded.encode("utf-8")) > 150_000:
        raise RequestError(413, "REVIEW_TOO_LARGE")
    now = _utc_now()
    values = {
        ":result": encoded, ":user": user_id, ":now": now,
        ":status": item["status"], ":next": version + 1,
    }
    guard = "attribute_not_exists(review_version)"
    if version:
        guard = "review_version = :previous"
        values[":previous"] = version
    try:
        updated = _table().update_item(
            Key={"PK": item["PK"], "SK": item["SK"]},
            UpdateExpression=("SET confirmed = :result, confirmed_by = :user, confirmed_at = :now, "
                              "updated_at = :now, review_version = :next"),
            ConditionExpression=f"#s = :status AND {guard}",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues=values, ReturnValues="ALL_NEW",
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            raise RequestError(409, "STALE_REVIEW") from None
        raise
    return _response(200, {"document": _public(updated["Attributes"], include_result=True)})


def lambda_handler(event, _context):
    try:
        user_id = _claims(event)
        method = event.get("requestContext", {}).get("http", {}).get("method")
        path = event.get("rawPath", "")
        if method == "POST" and path == "/documents":
            return _create(event, user_id)
        if method == "GET" and path == "/documents":
            return _list(event, user_id)
        doc_id = (event.get("pathParameters") or {}).get("document_id")
        detail = f"/documents/{doc_id}"
        if method == "GET" and path == detail:
            return _response(200, {"document": _public(_owned_document(event, user_id), True)})
        if (method, path) in (("GET", detail + "/original"), ("POST", detail + "/confirm")):
            item = _owned_document(event, user_id)
            if item["status"] not in ("SUCCEEDED", "NEEDS_REVIEW"):
                raise RequestError(409, "NOT_REVIEWABLE")
            if method == "GET":
                return _original(item, user_id)
            return _confirm(event, item, user_id)
        raise RequestError(404, "NOT_FOUND")
    except RequestError as error:
        return _response(error.status, {"error": error.code})
    except (BotoCoreError, ClientError, KeyError) as error:
        request_id = event.get("requestContext", {}).get("requestId", "unknown")
        LOGGER.error("Document API dependency failure type=%s request_id=%s",
                     type(error).__name__, request_id)
        return _response(500, {"error": "INTERNAL_ERROR"})
