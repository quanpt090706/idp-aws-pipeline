"""Lambda gửi email thông báo kết quả xử lý qua Amazon SES."""
import html
import json
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError, ClientError, ConnectionClosedError, EndpointConnectionError, ReadTimeoutError,
)

DOC_TYPE_MAP = {
    "INVOICE": "Hóa đơn (INVOICE)",
    "TRANSCRIPT": "Bảng điểm (TRANSCRIPT)",
}

USER_FRIENDLY_ERRORS = {
    "States.Timeout": "Quá trình xử lý tài liệu vượt quá thời gian tối đa cho phép (15 phút).",
    "INVALID_DOCUMENT_TYPE": "Loại tài liệu không được hỗ trợ (chỉ chấp nhận Hóa đơn hoặc Bảng điểm).",
    "UNEXPECTED_OCR_STATUS": "Kết quả nhận diện OCR không hợp lệ hoặc thiếu dữ liệu bắt buộc.",
    "TextractExecutionError": "Dịch vụ bóc tách tài liệu Amazon Textract gặp sự cố khi xử lý.",
    "States.TaskFailed": "Một tác vụ trong quy trình xử lý tài liệu gặp sự cố kỹ thuật.",
}

# Khởi tạo boto3 client ở module level để tái dùng HTTP connection (Keep-Alive) giữa các lần invoke
_AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-1")
# Leave time in the 30s invocation for the claim and the final DynamoDB write.
# Step Functions owns retries for known rejections.
_NO_RETRY = {"total_max_attempts": 1, "mode": "standard"}
_DDB_CONFIG = Config(connect_timeout=1, read_timeout=2, retries=_NO_RETRY)
ses_client = boto3.client(
    "ses", region_name=_AWS_REGION, config=Config(connect_timeout=2, read_timeout=6, retries=_NO_RETRY)
)
# SES trả các mã này khi chưa nhận yêu cầu: chắc chắn mail chưa đi, nhả giữ chỗ rồi thử lại.
RETRYABLE_SES_ERRORS = {"Throttling", "ThrottlingException", "TooManyRequestsException"}
# Lỗi phía máy chủ (5xx): SES có thể đã nhận mail rồi mới lỗi, không được gửi lại.
AMBIGUOUS_SES_ERRORS = {"InternalFailure", "ServiceUnavailable", "InternalServerError"}


class NotificationRetryableError(Exception):
    """SES đã từ chối yêu cầu và Step Functions có thể thử lại."""


def sanitize_header_value(val: str, max_length: int = 60) -> str:
    """Loại bỏ ký tự xuống dòng, thẻ HTML và giới hạn độ dài để chống Header/Subject Injection."""
    cleaned = re.sub(r"<[^>]*>", "", str(val))
    cleaned = re.sub(r"[\r\n\t]+", " ", cleaned).strip()
    if len(cleaned) > max_length:
        return cleaned[:max_length] + "..."
    return cleaned or "Tài liệu"


def get_recipient_email(
    user_id: str,
    document_id: str,
    event_email: Optional[str] = None
) -> Optional[str]:
    """
    Xác định email người nhận theo thứ tự ưu tiên:
    1. DEMO_NOTIFICATION_EMAIL / DEFAULT_RECIPIENT_EMAIL (Sandbox thực hành)
    2. event_email (truyền trong event)
    3. Tra cứu user_email từ DynamoDB Documents table
    4. Trả về None nếu không tìm thấy (không gửi cho chính sender).
    """
    demo_email = os.environ.get("DEMO_NOTIFICATION_EMAIL") or os.environ.get("DEFAULT_RECIPIENT_EMAIL")
    if demo_email and demo_email.strip():
        return demo_email.strip()

    if event_email and str(event_email).strip():
        return str(event_email).strip()

    table_name = os.environ.get("DOCUMENTS_TABLE")
    if table_name and user_id and document_id:
        try:
            dynamodb = boto3.resource("dynamodb", region_name=_AWS_REGION, config=_DDB_CONFIG)
            table = dynamodb.Table(table_name)
            resp = table.get_item(Key={"PK": f"USER#{user_id}", "SK": f"DOC#{document_id}"})
            item = resp.get("Item")
            if item and item.get("user_email"):
                return str(item["user_email"]).strip()
        except Exception as e:
            print(f"[WARN] Không thể đọc email từ DynamoDB: {e}")

    return None


def get_friendly_error_message(error_info: Any) -> str:
    """Chuyển đổi lỗi kỹ thuật sang thông điệp người dùng thân thiện, giấu hoàn toàn lỗi nội bộ."""
    if not error_info:
        return "Quá trình xử lý tài liệu gặp lỗi không xác định."

    err_type = ""
    if isinstance(error_info, dict):
        err_type = str(error_info.get("error_type") or error_info.get("Error") or "")
    elif isinstance(error_info, str):
        err_type = error_info

    return USER_FRIENDLY_ERRORS.get(err_type, "Đã xảy ra sự cố kỹ thuật trong quá trình xử lý tài liệu.")


def _notification_status(event: Dict[str, Any]) -> Optional[str]:
    status = event.get("status")
    ocr = event.get("ocr_result")
    if status != "FAILED" and isinstance(ocr, dict):
        return ocr.get("status") or status
    return status


def render_email_content(event: Dict[str, Any]) -> Dict[str, str]:
    """Tạo Subject, Body HTML và Plain Text an toàn, hỗ trợ cả nested ocr_result và flat payload."""
    raw_doc_id = str(event.get("document_id") or "N/A")
    raw_doc_type = event.get("document_type")
    doc_type_display = DOC_TYPE_MAP.get(raw_doc_type, "Không xác định")

    # Tên file cho tiêu đề (cắt ngắn 60 ký tự, bỏ thẻ HTML) vs thân email (giữ nguyên độ dài, chỉ bỏ ký tự điều khiển)
    file_name_original = str(event.get("file_name") or "Tài liệu")
    subject_file_name = sanitize_header_value(file_name_original, max_length=60)
    body_file_name = re.sub(r"[\r\n\t]+", " ", file_name_original).strip()

    # Đọc linh hoạt từ nested ocr_result hoặc flat fields
    ocr = event.get("ocr_result") if isinstance(event.get("ocr_result"), dict) else {}
    status = _notification_status(event) or "UNKNOWN"

    raw_conf = ocr.get("confidence") if "confidence" in ocr else event.get("confidence")
    if ocr.get("route") == "PDF_TEXT":
        raw_conf = None
    confidence_str = f"{raw_conf}%" if raw_conf is not None and str(raw_conf) != "N/A" else "Không có"

    # Trích xuất summary: Hỗ trợ cả dict và chuỗi JSON (json.loads)
    raw_summary = ocr.get("extracted") or event.get("summary") or {}
    if isinstance(raw_summary, str):
        try:
            summary: Dict[str, Any] = json.loads(raw_summary)
        except Exception as e:
            print(f"[WARN] Không thể parse chuỗi JSON extracted: {e}")
            summary = {}
    elif isinstance(raw_summary, dict):
        summary = raw_summary
    else:
        print(f"[WARN] Dữ liệu extracted không đúng định dạng (kiểu {type(raw_summary)}), bỏ qua.")
        summary = {}

    warnings: List[str] = ocr.get("warnings") or event.get("warnings") or []
    if not isinstance(warnings, list):
        warnings = [str(warnings)]
    warnings = [
        (w.get("message") or w.get("code") or "Hãy kiểm tra tài liệu.") if isinstance(w, dict) else str(w)
        for w in warnings if not isinstance(w, dict) or w.get("severity") != "INFO"
    ]

    error_info = event.get("error_info") or ocr.get("error_info") or {}

    # Xác định màu sắc & tiêu đề
    if status == "SUCCEEDED":
        badge_color = "#28a745"
        status_text = "Thành công (SUCCEEDED)"
        subject = f"[IDP] Xử lý thành công tài liệu: {subject_file_name}"
    elif status == "NEEDS_REVIEW":
        badge_color = "#fd7e14"
        status_text = "Cần kiểm tra lại (NEEDS_REVIEW)"
        subject = f"[IDP] Cảnh báo chất lượng tài liệu: {subject_file_name}"
    else:
        badge_color = "#dc3545"
        status_text = "Thất bại (FAILED)"
        subject = f"[IDP] Xử lý thất bại tài liệu: {subject_file_name}"

    extracted_rows_html = ""
    plain_extracted_lines = []

    if status in ("SUCCEEDED", "NEEDS_REVIEW") and summary:
        if raw_doc_type == "INVOICE" and isinstance(summary, dict):
            vendor = summary.get("vendor_name") or summary.get("vendor")
            if vendor is not None:
                vendor_esc = html.escape(str(vendor))
                extracted_rows_html += f"""
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold;">Đơn vị phát hành:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #e9ecef;">{vendor_esc}</td>
                </tr>"""
                plain_extracted_lines.append(f"Đơn vị phát hành: {vendor}")
            if "total_amount" in summary:
                total_amount = summary["total_amount"]
                total_text = "Chưa xác định" if total_amount is None else str(total_amount)
                total_esc = html.escape(total_text)
                extracted_rows_html += f"""
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold;">Tổng tiền thanh toán:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold; color: #1a73e8;">{total_esc}</td>
                </tr>"""
                plain_extracted_lines.append(f"Tổng tiền thanh toán: {total_text}")
        elif raw_doc_type == "TRANSCRIPT":
            if "student_name" in summary:
                name_esc = html.escape(str(summary["student_name"]))
                extracted_rows_html += f"""
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold;">Họ và tên:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #e9ecef;">{name_esc}</td>
                </tr>"""
                plain_extracted_lines.append(f"Họ và tên: {summary['student_name']}")
            gpa = summary.get("average_score") or summary.get("gpa")
            if gpa is not None:
                gpa_esc = html.escape(str(gpa))
                extracted_rows_html += f"""
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold;">Điểm trung bình (GPA):</td>
                    <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold; color: #1a73e8;">{gpa_esc}</td>
                </tr>"""
                plain_extracted_lines.append(f"Điểm trung bình (GPA): {gpa}")

        if not extracted_rows_html:
            raw_summary_esc = html.escape(json.dumps(summary, ensure_ascii=False))
            extracted_rows_html = f"""
            <tr>
                <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold;">Dữ liệu bóc tách:</td>
                <td style="padding: 10px; border-bottom: 1px solid #e9ecef;"><code>{raw_summary_esc}</code></td>
            </tr>"""
            plain_extracted_lines.append(f"Dữ liệu bóc tách: {json.dumps(summary, ensure_ascii=False)}")

    doc_id_esc = html.escape(raw_doc_id)
    file_name_esc = html.escape(body_file_name)
    doc_type_esc = html.escape(doc_type_display)

    rows_html = f"""
        <tr>
            <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold; width: 35%;">Mã tài liệu:</td>
            <td style="padding: 10px; border-bottom: 1px solid #e9ecef;"><code>{doc_id_esc}</code></td>
        </tr>
        <tr>
            <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold;">Tên file:</td>
            <td style="padding: 10px; border-bottom: 1px solid #e9ecef;">{file_name_esc}</td>
        </tr>
        <tr>
            <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold;">Loại tài liệu:</td>
            <td style="padding: 10px; border-bottom: 1px solid #e9ecef;">{doc_type_esc}</td>
        </tr>
        <tr>
            <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold;">Trạng thái:</td>
            <td style="padding: 10px; border-bottom: 1px solid #e9ecef;">
                <span style="display: inline-block; padding: 4px 10px; border-radius: 4px; color: #fff; background-color: {badge_color}; font-weight: bold;">
                    {status_text}
                </span>
            </td>
        </tr>
    """

    if status in ("SUCCEEDED", "NEEDS_REVIEW"):
        rows_html += f"""
        <tr>
            <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold;">Độ tin cậy OCR:</td>
            <td style="padding: 10px; border-bottom: 1px solid #e9ecef;">{confidence_str}</td>
        </tr>
        """
        rows_html += extracted_rows_html
        if warnings:
            warn_items = "".join([f"<li>{html.escape(str(w))}</li>" for w in warnings])
            rows_html += f"""
            <tr>
                <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold; color: #fd7e14;">Cảnh báo:</td>
                <td style="padding: 10px; border-bottom: 1px solid #e9ecef; color: #fd7e14;"><ul>{warn_items}</ul></td>
            </tr>
            """
    else:
        friendly_err = get_friendly_error_message(error_info)
        rows_html += f"""
        <tr>
            <td style="padding: 10px; border-bottom: 1px solid #e9ecef; font-weight: bold; color: #dc3545;">Lý do thất bại:</td>
            <td style="padding: 10px; border-bottom: 1px solid #e9ecef; color: #dc3545;">{html.escape(friendly_err)}</td>
        </tr>
        """

    html_body = f"""
    <!DOCTYPE html>
    <html>
    <head><meta charset="UTF-8"><title>{html.escape(subject)}</title></head>
    <body style="font-family: Arial, Helvetica, sans-serif; background-color: #f8f9fa; margin: 0; padding: 20px; color: #212529;">
        <table align="center" border="0" cellpadding="0" cellspacing="0" width="600" style="background-color: #ffffff; border-radius: 8px; overflow: hidden; box-shadow: 0 4px 6px rgba(0,0,0,0.05); border: 1px solid #dee2e6;">
            <tr>
                <td style="background-color: #1a73e8; padding: 20px; text-align: center; color: #ffffff;">
                    <h2 style="margin: 0; font-size: 20px;">HỆ THỐNG XỬ LÝ HÓA ĐƠN & BẢNG ĐIỂM (IDP PIPELINE)</h2>
                </td>
            </tr>
            <tr>
                <td style="padding: 30px 25px;">
                    <p style="font-size: 15px; margin-top: 0;">Xin chào,</p>
                    <p style="font-size: 14px; color: #495057;">Tài liệu của bạn đã được xử lý tự động trên AWS. Dưới đây là thông tin chi tiết:</p>
                    <table border="0" cellpadding="0" cellspacing="0" width="100%" style="margin: 20px 0; border: 1px solid #e9ecef; border-collapse: collapse; font-size: 14px;">
                        {rows_html}
                    </table>
                    <p style="font-size: 13px; color: #6c757d; margin-top: 25px; line-height: 1.5;">* Đây là email thông báo tự động từ hệ thống IDP Pipeline. Vui lòng không trả lời trực tiếp email này.</p>
                </td>
            </tr>
            <tr>
                <td style="background-color: #f1f3f5; padding: 15px; text-align: center; font-size: 12px; color: #868e96;">
                    Đồ án môn Điện toán đám mây — AWS Serverless IDP Pipeline
                </td>
            </tr>
        </table>
    </body>
    </html>
    """

    plain_text_lines = [
        "HỆ THỐNG XỬ LÝ HÓA ĐƠN & BẢNG ĐIỂM (IDP PIPELINE)",
        "--------------------------------------------------",
        f"Mã tài liệu: {raw_doc_id}",
        f"Tên file: {body_file_name}",
        f"Loại tài liệu: {doc_type_display}",
        f"Trạng thái: {status_text}",
    ]

    if status in ("SUCCEEDED", "NEEDS_REVIEW"):
        plain_text_lines.append(f"Độ tin cậy OCR: {confidence_str}")
        if plain_extracted_lines:
            plain_text_lines.extend(plain_extracted_lines)
        if warnings:
            plain_text_lines.append(f"Cảnh báo: {', '.join([str(w) for w in warnings])}")
    else:
        plain_text_lines.append(f"Lý do thất bại: {get_friendly_error_message(error_info)}")

    plain_text_lines.extend([
        "--------------------------------------------------",
        "Vui lòng kiểm tra trên giao diện web để xem kết quả chi tiết."
    ])

    return {"subject": subject, "html": html_body, "text": "\n".join(plain_text_lines)}



def _claim(table: Any, key: Dict[str, str], execution_id: str, status: Optional[str], owner: str) -> str:
    """Giữ chỗ gửi email cho đúng 1 execution trước khi gọi SES.

    Pha 1 ghi CLAIMED; lần ghi này mơ hồ (mất phản hồi) thì lần thử lại vẫn giữ chỗ lại được.
    Pha 2 ghi SENDING kèm `owner` (request id của lần gọi Lambda). Nếu pha 2 lỗi, đọc lại bản ghi:
    chính lần gọi này giữ SENDING thì gửi tiếp; còn CLAIMED thì báo retry.

    Trả "OWNED" (được gửi), "DUPLICATE" (đã gửi/không khớp tài liệu) hoặc "UNKNOWN"
    (một lần gọi khác đã tới SENDING mà chưa có MessageId: không rõ mail đã đi hay chưa).
    """
    try:
        table.update_item(
            Key=key,
            UpdateExpression=(
                "SET notification_execution = :exec, notification_status = :status, "
                "notification_claimed_at = :now, notification_state = :claimed "
                "REMOVE notification_message_id, notification_owner"
            ),
            ConditionExpression=(
                "sfn_execution_id = :exec AND #s = :status AND "
                "(attribute_not_exists(notification_execution) OR notification_execution <> :exec "
                "OR notification_state = :claimed)"
            ),
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":exec": execution_id, ":status": status,
                ":now": datetime.now(timezone.utc).isoformat(), ":claimed": "CLAIMED",
            },
        )
    except ClientError as err:
        if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise NotificationRetryableError(f"claim write failed: {err.response['Error']['Code']}") from err
        return _existing_claim(table, key, execution_id)
    except BotoCoreError as err:
        raise NotificationRetryableError(f"claim write failed: {type(err).__name__}") from err

    try:
        table.update_item(
            Key=key,
            UpdateExpression="SET notification_state = :sending, notification_owner = :owner",
            ConditionExpression=(
                "notification_execution = :exec AND (notification_state = :claimed "
                "OR (notification_state = :sending AND notification_owner = :owner))"
            ),
            ExpressionAttributeValues={
                ":exec": execution_id, ":claimed": "CLAIMED", ":sending": "SENDING", ":owner": owner,
            },
        )
        return "OWNED"
    except (BotoCoreError, ClientError) as err:
        if isinstance(err, ClientError) and err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return _existing_claim(table, key, execution_id)
        try:
            item = table.get_item(Key=key, ConsistentRead=True).get("Item", {})
        except (BotoCoreError, ClientError):
            raise NotificationRetryableError("claim state unknown") from err
        if (item.get("notification_execution") == execution_id and item.get("notification_state") == "SENDING"
                and item.get("notification_owner") == owner):
            return "OWNED"  # pha 2 đã ghi nhưng mất phản hồi: chính lần gọi này giữ chỗ
        raise NotificationRetryableError("claim not confirmed") from err


def _existing_claim(table: Any, key: Dict[str, str], execution_id: str) -> str:
    try:
        item = table.get_item(Key=key, ConsistentRead=True).get("Item", {})
    except (BotoCoreError, ClientError) as err:
        raise NotificationRetryableError("claim state unreadable") from err
    # Bản ghi cũ (trước khi có notification_state) cũng chưa chắc mail đã đi.
    if (item.get("notification_execution") == execution_id
            and item.get("notification_state") in ("SENDING", None)
            and not item.get("notification_message_id")):
        return "UNKNOWN"
    return "DUPLICATE"


def _release_claim(table: Any, key: Dict[str, str], execution_id: str, owner: str) -> bool:
    """Nhả giữ chỗ của chính lần gọi này. Trả True khi chắc chắn đã nhả."""
    try:
        table.update_item(
            Key=key,
            UpdateExpression=(
                "REMOVE notification_execution, notification_status, notification_claimed_at, "
                "notification_state, notification_owner"
            ),
            ConditionExpression="notification_execution = :exec AND notification_owner = :owner",
            ExpressionAttributeValues={":exec": execution_id, ":owner": owner},
        )
        return True
    except Exception:  # lệnh có thể đã ghi mà mất phản hồi: đọc lại cho chắc
        try:
            item = table.get_item(Key=key, ConsistentRead=True).get("Item", {})
        except Exception:
            return False
        return not (item.get("notification_execution") == execution_id
                    and item.get("notification_owner") == owner)


def lambda_handler(event: Dict[str, Any], context: Any = None) -> Dict[str, Any]:
    result = _notify(event, context)
    if result["status"] in {"UNKNOWN_DELIVERY", "FAILED_TO_SEND", "ERROR", "SKIPPED_NO_RECIPIENT"}:
        print(json.dumps({"event": "notification_delivery_issue", "status": result["status"]}))
    return result


def _notify(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Handler gửi email qua Amazon SES.
    Chỉ ném NotificationRetryableError để Step Functions thử lại khi SES từ chối tạm thời.
    """
    try:
        user_id = str(event.get("user_id") or "")
        document_id = str(event.get("document_id") or "")
        print(f"[INFO] Bắt đầu gửi email thông báo: doc_id={document_id}, user_id={user_id}")

        recipient = get_recipient_email(user_id, document_id, event.get("recipient_email"))
        if not recipient:
            print(f"[INFO] Không tìm thấy email người nhận cho doc_id={document_id}. Bỏ qua gửi email.")
            return {
                "status": "SKIPPED_NO_RECIPIENT",
                "message": "Không tìm thấy địa chỉ email người nhận",
                "document_id": document_id
            }

        sender = os.environ.get("SENDER_EMAIL", "noreply@idp-pipeline.aws")
        content = render_email_content(event)

        table = None
        table_name = os.environ.get("DOCUMENTS_TABLE")
        execution_id = event.get("execution_id")
        if table_name and execution_id and user_id and document_id:
            table = boto3.resource("dynamodb", region_name=_AWS_REGION, config=_DDB_CONFIG).Table(table_name)
            key = {"PK": f"USER#{user_id}", "SK": f"DOC#{document_id}"}
            status = _notification_status(event)
            owner = getattr(context, "aws_request_id", None) or str(uuid.uuid4())
            claim = _claim(table, key, execution_id, status, owner)
            if claim != "OWNED":
                print(
                    f"[INFO] Không gửi email ({claim}): doc_id={document_id}, "
                    f"execution_id={execution_id}, status={status}"
                )
                outcome = "UNKNOWN_DELIVERY" if claim == "UNKNOWN" else "SKIPPED_DUPLICATE"
                return {"status": outcome, "document_id": document_id}
        else:
            print(
                f"[WARN] Thiếu DOCUMENTS_TABLE hoặc thông tin execution/tài liệu, "
                f"gửi email theo luồng cũ: doc_id={document_id}"
            )

        try:
            response = ses_client.send_email(
                Source=sender,
                Destination={"ToAddresses": [recipient]},
                Message={
                    "Subject": {"Data": content["subject"], "Charset": "UTF-8"},
                    "Body": {
                        "Html": {"Data": content["html"], "Charset": "UTF-8"},
                        "Text": {"Data": content["text"], "Charset": "UTF-8"}
                    }
                }
            )
        except ClientError as err:
            err_code = err.response.get("Error", {}).get("Code", "Unknown")
            err_msg = err.response.get("Error", {}).get("Message", "")
            # Xét 5xx trước: 503 kèm mã Throttling vẫn chưa chắc SES chưa nhận mail.
            http_status = err.response.get("ResponseMetadata", {}).get("HTTPStatusCode") or 0
            if table is not None and (err_code in AMBIGUOUS_SES_ERRORS or http_status >= 500):
                # Giữ nguyên SENDING: lần replay sẽ trả UNKNOWN_DELIVERY thay vì gửi trùng.
                print(f"[WARN] SES lỗi phía máy chủ ({err_code}), không rõ mail đã đi chưa: doc_id={document_id}")
                return {"status": "UNKNOWN_DELIVERY", "document_id": document_id, "error_code": err_code}

            if table is not None and err_code in RETRYABLE_SES_ERRORS:
                if not _release_claim(table, key, execution_id, owner):
                    # Claim còn nguyên thì lần thử lại sẽ bị bỏ qua: báo rõ thay vì retry vô ích.
                    print(f"[WARN] Không thể giải phóng giữ chỗ email, không gửi lại: doc_id={document_id}")
                    return {"status": "FAILED_TO_SEND", "error_code": err_code,
                            "error_message": err_msg, "claim_released": False}
                raise NotificationRetryableError(f"{err_code}: {err_msg}") from err

            print(f"[WARN] Lỗi khi gọi Amazon SES ({err_code}): {err_msg}. Nuốt lỗi bảo vệ pipeline.")
            if table is not None:
                try:  # SES từ chối hẳn: biết chắc mail chưa đi, đánh dấu để lần replay không báo "không rõ".
                    table.update_item(
                        Key=key, UpdateExpression="SET notification_state = :rejected",
                        ConditionExpression="notification_execution = :exec AND notification_owner = :owner",
                        ExpressionAttributeValues={":rejected": "REJECTED", ":exec": execution_id, ":owner": owner},
                    )
                except Exception as mark_error:
                    print(f"[WARN] Không ghi được trạng thái REJECTED: doc_id={document_id}, "
                          f"lỗi={type(mark_error).__name__}")
            return {
                "status": "FAILED_TO_SEND",
                "error_code": err_code,
                "error_message": err_msg
            }
        except (EndpointConnectionError, ReadTimeoutError, ConnectionClosedError) as err:
            if table is None:
                raise
            print(f"[WARN] Không xác định được kết quả gửi email: doc_id={document_id}, lỗi={err}")
            return {"status": "UNKNOWN_DELIVERY", "document_id": document_id}

        msg_id = response.get("MessageId", "mock-message-id")
        if table is not None:
            try:
                table.update_item(
                    Key=key,
                    UpdateExpression="SET notification_message_id = :id, notification_state = :sent",
                    ConditionExpression="notification_execution = :exec AND notification_owner = :owner",
                    ExpressionAttributeValues={
                        ":id": msg_id, ":exec": execution_id, ":owner": owner, ":sent": "SENT",
                    },
                )
            except Exception as err:
                print(f"[WARN] Không thể lưu MessageId cho doc_id={document_id}: {err}")
        print(f"[INFO] Gửi email thành công tới {recipient}, MessageId: {msg_id}")
        return {
            "status": "SENT",
            "message_id": msg_id,
            "recipient": recipient
        }
    except NotificationRetryableError:
        raise
    except Exception as err:
        print(f"[WARN] Ngoại lệ bất ngờ khi xử lý gửi thông báo: {err}. Nuốt lỗi bảo vệ pipeline.")
        return {
            "status": "ERROR",
            "error": str(err)
        }
