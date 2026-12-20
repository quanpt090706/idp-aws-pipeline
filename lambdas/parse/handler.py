"""Handle Textract SNS completion notifications and resume Step Functions.

This Lambda retrieves every Textract result page, stores the raw response in
S3, normalizes it with the offline parsers, and sends a small callback payload
to the Step Functions task token saved by StartJob.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable
from urllib.parse import quote

import boto3
from botocore.exceptions import ClientError

try:  # Package import for local tests.
    from .parsers import parse_invoice, parse_transcript
    from .parsers.inspection import Inspection, inspect_document, ocr_text
except ImportError:  # Top-level import in the Lambda ZIP.
    from parsers import parse_invoice, parse_transcript
    from parsers.inspection import Inspection, inspect_document, ocr_text


LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)

MAX_EXPENSE_RESULTS = 20
MAX_DOCUMENT_RESULTS = 1_000
MAX_CALLBACK_BYTES = 240_000
SUCCESS_STATUSES = {"SUCCEEDED", "PARTIAL_SUCCESS"}
DOCUMENT_TYPE_BY_API = {
    "StartExpenseAnalysis": "INVOICE",
    "StartDocumentAnalysis": "TRANSCRIPT",
}


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Process all SNS messages included in the Lambda invocation."""

    notifications = _notifications(event)
    settings = _settings()
    results = [_process_notification(item, settings) for item in notifications]
    return {"processed": len(results), "results": results}


def _process_notification(
    notification: dict[str, Any], settings: dict[str, str]
) -> dict[str, Any]:
    job_id = _required_text(notification, "JobId")
    textract_status = _required_text(notification, "Status").upper()
    callback = _load_callback(settings["job_callbacks_table"], job_id)

    if callback.get("callback_status") == "COMPLETED":
        LOGGER.info("Skipping duplicate Textract callback job_id=%s", job_id)
        return {"job_id": job_id, "status": "ALREADY_COMPLETED"}

    _required_text(callback, "task_token")
    document_id = _required_text(callback, "document_id")

    if textract_status not in SUCCESS_STATUSES:
        cause = str(notification.get("StatusMessage") or textract_status)
        _deliver_callback(
            settings["job_callbacks_table"], job_id, callback, "FAILED", None, cause=cause
        )
        LOGGER.warning(
            "Textract job failed document_id=%s job_id=%s status=%s",
            document_id,
            job_id,
            textract_status,
        )
        return {"job_id": job_id, "status": "FAILED"}

    try:
        document_type = _document_type(callback, notification)
        raw_result = _get_all_results(job_id, document_type)
        inspection = inspect_document(ocr_text(raw_result))
        language, order = _record_inspection(
            settings["documents_table"], callback, document_type, inspection
        )
        normalized = normalize_textract(raw_result, document_type, inspection, language, order,
                                        textract_status)

        output = store_result(
            settings["s3_results_bucket"], _required_text(callback, "user_id"),
            document_id, raw_result, normalized,
        )
        result_key, result_status = output["s3_result_key"], output["status"]
        output_json = json.dumps(
            output, ensure_ascii=False, separators=(",", ":"), default=_json_default
        )
        if len(output_json.encode("utf-8")) > MAX_CALLBACK_BYTES:
            raise RuntimeError("Normalized callback exceeds the safe payload size.")

    except Exception as error:
        LOGGER.exception(
            "Failed to process Textract result document_id=%s job_id=%s",
            document_id,
            job_id,
        )
        _deliver_callback(
            settings["job_callbacks_table"], job_id, callback, "FAILED", None, cause=str(error)
        )
        return {"job_id": job_id, "status": "FAILED"}

    _deliver_callback(
        settings["job_callbacks_table"], job_id, callback, result_status, result_key, output=output_json
    )
    LOGGER.info(
        "Completed Textract callback document_id=%s job_id=%s status=%s",
        document_id,
        job_id,
        result_status,
    )
    return {
        "job_id": job_id,
        "document_id": document_id,
        "status": result_status,
        "s3_result_key": result_key,
    }


def _notifications(event: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(event, dict):
        raise ValueError("SNS event must be a JSON object.")

    records = event.get("Records")
    if records is None:
        if event.get("JobId") and event.get("Status"):
            return [event]
        raise ValueError("SNS event does not contain Records.")
    if not isinstance(records, list) or not records:
        raise ValueError("SNS event Records must be a non-empty list.")

    notifications: list[dict[str, Any]] = []
    for record in records:
        message = (record.get("Sns") or {}).get("Message") if isinstance(record, dict) else None
        if not isinstance(message, str):
            raise ValueError("SNS record does not contain a string Message.")
        try:
            decoded = json.loads(message)
        except json.JSONDecodeError as error:
            raise ValueError("SNS Message is not valid JSON.") from error
        if not isinstance(decoded, dict):
            raise ValueError("SNS Message must decode to a JSON object.")
        notifications.append(decoded)
    return notifications


def _settings() -> dict[str, str]:
    names = {
        "documents_table": "DOCUMENTS_TABLE",
        "job_callbacks_table": "JOB_CALLBACKS_TABLE",
        "s3_results_bucket": "S3_RESULTS_BUCKET",
    }
    settings: dict[str, str] = {}
    missing: list[str] = []
    for setting_name, environment_name in names.items():
        value = os.environ.get(environment_name, "").strip()
        if value:
            settings[setting_name] = value
        else:
            missing.append(environment_name)
    if missing:
        raise RuntimeError(
            "Missing required environment variables: " + ", ".join(sorted(missing))
        )
    return settings


def _load_callback(table_name: str, job_id: str) -> dict[str, Any]:
    response = _client("dynamodb").get_item(
        TableName=table_name,
        Key={"job_id": {"S": job_id}},
        ConsistentRead=True,
    )
    item = response.get("Item")
    if not item:
        raise LookupError(f"No callback record found for Textract job {job_id}.")
    return {name: _dynamodb_value(value) for name, value in item.items()}


def _document_type(
    callback: dict[str, Any], notification: dict[str, Any]
) -> str:
    document_type = str(callback.get("document_type") or "").upper()
    if not document_type:
        document_type = DOCUMENT_TYPE_BY_API.get(str(notification.get("API")), "")
    if document_type not in {"INVOICE", "TRANSCRIPT"}:
        raise ValueError("Cannot determine a supported document_type for callback.")
    return document_type


def _get_all_results(job_id: str, document_type: str) -> dict[str, Any]:
    textract = _client("textract")
    get_page: Callable[..., dict[str, Any]]
    if document_type == "INVOICE":
        get_page = textract.get_expense_analysis
        max_results = MAX_EXPENSE_RESULTS
    else:
        get_page = textract.get_document_analysis
        max_results = MAX_DOCUMENT_RESULTS

    combined: dict[str, Any] = {}
    next_token: str | None = None
    while True:
        arguments: dict[str, Any] = {
            "JobId": job_id,
            "MaxResults": max_results,
        }
        if next_token:
            arguments["NextToken"] = next_token
        page = get_page(**arguments)
        _merge_result_page(combined, page)
        next_token = page.get("NextToken")
        if not next_token:
            return combined


def _merge_result_page(
    combined: dict[str, Any], page: dict[str, Any]
) -> None:
    for key, value in page.items():
        if key in {"NextToken", "ResponseMetadata"}:
            continue
        if isinstance(value, list):
            combined.setdefault(key, []).extend(value)
        elif key == "DocumentMetadata" and isinstance(value, dict):
            current_pages = int((combined.get(key) or {}).get("Pages") or 0)
            new_pages = int(value.get("Pages") or 0)
            combined[key] = {**value, "Pages": max(current_pages, new_pages)}
        elif key not in combined:
            combined[key] = value


def normalize_textract(raw, document_type, inspection, language, order, job_status):
    if document_type == "INVOICE":
        normalized = parse_invoice(raw, requested_date_order=order, date_evidence=inspection.date_orders)
    else:
        normalized = parse_transcript(raw)
    normalized["warnings"].extend(inspection.warnings(language, document_type))
    if job_status == "PARTIAL_SUCCESS":
        normalized["warnings"].append({
            "code": "TEXTRACT_PARTIAL_SUCCESS",
            "field": "document",
            "message": "Textract returned only part of the document result.",
        })
    return normalized


def store_result(bucket, user_id, document_id, raw_result, normalized):
    """Store raw data in S3 and return only the normalized workflow payload."""
    result_key = _result_key(user_id, document_id)
    _store_raw_result(bucket, result_key, raw_result)
    return {"s3_result_key": result_key, **workflow_result(raw_result, normalized)}


def workflow_result(raw_result, normalized):
    threshold = float(os.environ.get("CONFIDENCE_THRESHOLD", "80.0"))
    if normalized["confidence"] < threshold and raw_result.get("engine") != "PDF_TEXT":
        normalized["warnings"].append({
            "field": "document", "code": "LOW_OVERALL_CONFIDENCE",
            "message": f"Độ tin cậy tổng thể dưới ngưỡng {threshold:g}%.",
        })
    result_status = _result_status(normalized)
    return {
        "status": result_status,
        "confidence": normalized["confidence"],
        "extracted": normalized["extracted"],
        "warnings": normalized["warnings"],
    }


def _record_inspection(
    table: str, callback: dict[str, Any], document_type: str, inspection: Inspection,
    *, engine: str = "TEXTRACT", execution_id: str | None = None,
) -> tuple[str, str]:
    """Save OCR signals and read the original upload hints in the same operation."""
    user_id = _required_text(callback, "user_id")
    document_id = _required_text(callback, "document_id")
    language = inspection.language
    guard = "#s = :processing AND document_type = :kind"
    if execution_id:
        guard += " AND sfn_execution_id = :execution"
    response = _client("dynamodb").update_item(
        TableName=table,
        Key={"PK": {"S": f"USER#{user_id}"}, "SK": {"S": f"DOC#{document_id}"}},
        ConditionExpression=guard,
        ExpressionAttributeNames={"#s": "status"},
        UpdateExpression=(
            "SET detected_language = :detected, effective_language = :effective, "
            "detected_document_type = :detected_type, ocr_engine = :engine"
        ),
        ExpressionAttributeValues={
            ":processing": {"S": "PROCESSING"},
            ":kind": {"S": document_type},
            ":detected": {"S": language},
            ":effective": {"S": language if language in ("vi", "en") else "UNKNOWN"},
            ":detected_type": {"S": inspection.document_type},
            ":engine": {"S": engine},
            **({":execution": {"S": execution_id}} if execution_id else {}),
        },
        ReturnValues="ALL_NEW",
    )
    attributes = response.get("Attributes", {})
    return (
        attributes.get("requested_language", {}).get("S", "AUTO"),
        attributes.get("requested_date_order", {}).get("S", "AUTO"),
    )


def _result_status(normalized: dict[str, Any]) -> str:
    threshold = float(os.environ.get("CONFIDENCE_THRESHOLD", "80.0"))
    confidence = float(normalized.get("confidence") or 0.0)
    warnings = normalized.get("warnings") or []
    needs_review = any(
        not isinstance(w, dict) or w.get("severity") != "INFO" for w in warnings
    )
    return "NEEDS_REVIEW" if needs_review or confidence < threshold else "SUCCEEDED"


def _result_key(user_id: str, document_id: str) -> str:
    now = datetime.now(timezone.utc)
    safe_user_id = quote(user_id, safe="")
    safe_document_id = quote(document_id, safe="")
    return (
        f"user_id={safe_user_id}/year={now.year:04d}/month={now.month:02d}/"
        f"{safe_document_id}.json"
    )


def _store_raw_result(
    bucket: str, result_key: str, raw_result: dict[str, Any]
) -> None:
    body = json.dumps(
        raw_result, ensure_ascii=False, default=_json_default
    ).encode("utf-8")
    _client("s3").put_object(
        Bucket=bucket,
        Key=result_key,
        Body=body,
        ContentType="application/json",
    )


def _deliver_callback(
    table: str, job_id: str, callback: dict[str, Any], status: str, result_key: str | None,
    *, output: str | None = None, cause: str = "",
) -> None:
    """Retry a stale token once if StartJob replaced it for this same job."""
    client = _client("stepfunctions")
    token = _required_text(callback, "task_token")

    def send(current_token: str) -> None:
        if output is not None:
            client.send_task_success(taskToken=current_token, output=output)
        else:
            client.send_task_failure(
                taskToken=current_token, error="TextractExecutionError",
                cause=(cause or "Textract processing failed.")[:1_000],
            )

    try:
        send(token)
    except ClientError as error:
        if error.response["Error"]["Code"] not in {"TaskTimedOut", "InvalidToken", "TaskDoesNotExist"}:
            raise
        current = _load_callback(table, job_id)
        if current.get("callback_status") == "COMPLETED":
            return
        if any(current.get(k) != callback.get(k) for k in ("user_id", "document_id", "document_type", "attempt")):
            raise
        replacement = _required_text(current, "task_token")
        if replacement == token:
            raise
        token = replacement
        send(token)

    # Once Step Functions accepted the callback, never send the opposite outcome.
    try:
        _mark_completed(table, job_id, status, result_key, token)
    except Exception:
        LOGGER.exception("Failed to mark Textract callback completed job_id=%s", job_id)


def _mark_completed(
    table_name: str,
    job_id: str,
    status: str,
    result_key: str | None,
    token: str,
) -> None:
    values: dict[str, dict[str, str]] = {
        ":token": {"S": token},
        ":callback_status": {"S": "COMPLETED"},
        ":result_status": {"S": status},
        ":completed_at": {"S": datetime.now(timezone.utc).isoformat()},
    }
    expression = (
        "SET callback_status = :callback_status, "
        "result_status = :result_status, completed_at = :completed_at"
    )
    if result_key is not None:
        expression += ", result_s3_key = :result_s3_key"
        values[":result_s3_key"] = {"S": result_key}
    _client("dynamodb").update_item(
        TableName=table_name,
        Key={"job_id": {"S": job_id}},
        UpdateExpression=expression,
        ConditionExpression="task_token = :token",
        ExpressionAttributeValues=values,
    )


def _required_text(source: dict[str, Any], field_name: str) -> str:
    value = source.get(field_name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid required field: {field_name}")
    return value.strip()


def _dynamodb_value(value: dict[str, Any]) -> Any:
    if "S" in value:
        return value["S"]
    if "N" in value:
        candidate = Decimal(value["N"])
        return int(candidate) if candidate == candidate.to_integral_value() else float(candidate)
    if "BOOL" in value:
        return bool(value["BOOL"])
    if "NULL" in value:
        return None
    raise ValueError("Unsupported DynamoDB callback attribute type.")


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _client(service_name: str) -> Any:
    return boto3.client(service_name)
