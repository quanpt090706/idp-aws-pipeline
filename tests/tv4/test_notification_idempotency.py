"""Kiểm thử gửi thông báo qua SES và giữ chỗ trên DynamoDB bằng Moto."""

import boto3
import pytest
from botocore.exceptions import ReadTimeoutError
from botocore.stub import Stubber
from moto import mock_aws
from moto.core import DEFAULT_ACCOUNT_ID
from moto.ses import ses_backends

from lambdas.notification import handler


KEY = {"PK": "USER#user-1", "SK": "DOC#doc-1"}
EXECUTION_ID = "arn:aws:states:ap-southeast-1:123456789012:execution:pipeline:run-1"
SENDER = "noreply@example.com"
RECIPIENT = "student@example.com"


@pytest.fixture
def aws(monkeypatch):
    with mock_aws():
        monkeypatch.setenv("DOCUMENTS_TABLE", "documents")
        monkeypatch.setenv("SENDER_EMAIL", SENDER)
        monkeypatch.setenv("DEMO_NOTIFICATION_EMAIL", RECIPIENT)
        region = handler.ses_client.meta.region_name
        table = boto3.resource("dynamodb", region_name=region).create_table(
            TableName="documents",
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        table.put_item(Item={**KEY, "status": "SUCCEEDED", "sfn_execution_id": EXECUTION_ID})
        handler.ses_client.verify_email_identity(EmailAddress=SENDER)
        handler.ses_client.verify_email_identity(EmailAddress=RECIPIENT)
        yield table, ses_backends[DEFAULT_ACCOUNT_ID][region].sent_messages


@pytest.fixture
def event():
    return {
        "document_id": "doc-1",
        "user_id": "user-1",
        "execution_id": EXECUTION_ID,
        "document_type": "INVOICE",
        "file_name": "invoice.pdf",
        "ocr_result": {"status": "SUCCEEDED", "extracted": {"vendor_name": "Demo"}},
    }


@pytest.mark.parametrize("status", ["SUCCEEDED", "NEEDS_REVIEW", "FAILED"])
def test_notification_replay_sends_once(aws, event, status):
    table, messages = aws
    table.put_item(Item={**KEY, "status": status, "sfn_execution_id": EXECUTION_ID})
    if status == "FAILED":
        del event["ocr_result"]
        event.update(status="FAILED", error_info={"Error": "States.Timeout"})
    else:
        event["ocr_result"]["status"] = status

    sent = handler.lambda_handler(event)
    assert sent["status"] == "SENT"
    assert handler.lambda_handler(event)["status"] == "SKIPPED_DUPLICATE"
    assert len(messages) == 1
    row = table.get_item(Key=KEY)["Item"]
    assert row["notification_execution"] == EXECUTION_ID
    assert row["notification_status"] == status
    assert row["notification_claimed_at"]
    assert row["notification_state"] == "SENT"
    assert row["notification_message_id"] == sent["message_id"] == messages[0].id


@pytest.mark.parametrize("status,execution_id", [
    ("NEEDS_REVIEW", EXECUTION_ID),
    ("SUCCEEDED", EXECUTION_ID + "-other"),
])
def test_claim_requires_matching_status_and_execution(aws, event, status, execution_id):
    table, messages = aws
    row = {**KEY, "status": status, "sfn_execution_id": execution_id}
    table.put_item(Item=row)

    assert handler.lambda_handler(event)["status"] == "SKIPPED_DUPLICATE"
    assert messages == []
    assert table.get_item(Key=KEY)["Item"] == row


def test_throttling_releases_claim_and_allows_retry(aws, event):
    table, messages = aws
    assert handler.ses_client.meta.config.retries["total_max_attempts"] == 1

    with Stubber(handler.ses_client) as stubber:
        stubber.add_client_error("send_email", service_error_code="Throttling", http_status_code=429)
        with pytest.raises(handler.NotificationRetryableError, match="Throttling"):
            handler.lambda_handler(event)
        stubber.assert_no_pending_responses()

    row = table.get_item(Key=KEY)["Item"]
    assert "notification_execution" not in row
    assert "notification_status" not in row
    assert "notification_claimed_at" not in row
    assert messages == []
    assert handler.lambda_handler(event)["status"] == "SENT"
    assert handler.lambda_handler(event)["status"] == "SKIPPED_DUPLICATE"
    assert len(messages) == 1


def test_read_timeout_after_ses_accepts_keeps_claim(aws, event, monkeypatch):
    table, messages = aws
    send_email = handler.ses_client.send_email

    def accept_then_timeout(**kwargs):
        send_email(**kwargs)
        raise ReadTimeoutError(endpoint_url=handler.ses_client.meta.endpoint_url)

    monkeypatch.setattr(handler.ses_client, "send_email", accept_then_timeout)

    assert handler.lambda_handler(event)["status"] == "UNKNOWN_DELIVERY"
    row = table.get_item(Key=KEY)["Item"]
    assert row["notification_execution"] == EXECUTION_ID
    assert row["notification_status"] == "SUCCEEDED"
    assert row["notification_claimed_at"]
    assert "notification_message_id" not in row
    # Không gửi lại, nhưng báo đúng là chưa rõ kết quả (SES có thể đã nhận mail).
    assert handler.lambda_handler(event)["status"] == "UNKNOWN_DELIVERY"
    assert len(messages) == 1


def test_permanent_ses_rejection_keeps_claim(aws, event):
    table, messages = aws
    with Stubber(handler.ses_client) as stubber:
        stubber.add_client_error("send_email", service_error_code="MessageRejected")
        result = handler.lambda_handler(event)
        stubber.assert_no_pending_responses()

    assert result["status"] == "FAILED_TO_SEND"
    assert result["error_code"] == "MessageRejected"
    assert table.get_item(Key=KEY)["Item"]["notification_execution"] == EXECUTION_ID
    assert table.get_item(Key=KEY)["Item"]["notification_state"] == "REJECTED"
    assert handler.lambda_handler(event)["status"] == "SKIPPED_DUPLICATE"
    assert messages == []


@pytest.mark.parametrize("missing", ["execution_id", "DOCUMENTS_TABLE"])
def test_legacy_notification_sends_without_claim(aws, event, monkeypatch, missing):
    table, messages = aws
    if missing == "execution_id":
        del event["execution_id"]
    else:
        monkeypatch.delenv("DOCUMENTS_TABLE")

    assert handler.lambda_handler(event)["status"] == "SENT"
    assert len(messages) == 1
    assert "notification_execution" not in table.get_item(Key=KEY)["Item"]


def test_invoice_renders_vendor_name_before_legacy_vendor(event):
    event["ocr_result"]["extracted"] = {"vendor_name": "Demo & Co", "vendor": "Legacy vendor"}

    content = handler.render_email_content(event)

    assert "Demo &amp; Co" in content["html"]
    assert "Demo & Co" in content["text"]
    assert "Legacy vendor" not in content["html"]
    assert "Legacy vendor" not in content["text"]


def _asl_failure_update(table, execution_id):
    """Áp nguyên UpdateItem của HandleFailure trong ASL (thay các giá trị $$/$. bằng giá trị test)."""
    import json
    from pathlib import Path

    asl = json.loads((Path(__file__).parents[2] / "infra/step_functions/state_machine.asl.json")
                     .read_text(encoding="utf-8"))
    params = asl["States"]["HandleFailure"]["Parameters"]
    runtime = {":exec_id": execution_id, ":error_reason": '{"Error":"States.TaskFailed"}',
               ":now": "2026-12-18T00:00:00Z"}
    values = {name: runtime.get(name, spec.get("S")) for name, spec in params["ExpressionAttributeValues"].items()}
    table.update_item(
        Key=KEY, UpdateExpression=params["UpdateExpression"],
        ConditionExpression=params["ConditionExpression"],
        ExpressionAttributeNames=params["ExpressionAttributeNames"], ExpressionAttributeValues=values,
    )


def test_early_failure_before_processing_still_sends_one_failure_email(aws, event):
    """Workflow hỏng trước SetProcessingStatus: bản ghi chưa có sfn_execution_id."""
    table, messages = aws
    table.put_item(Item={**KEY, "status": "QUEUED"})
    _asl_failure_update(table, EXECUTION_ID)
    assert table.get_item(Key=KEY)["Item"]["sfn_execution_id"] == EXECUTION_ID

    failure = {**event, "status": "FAILED", "error_info": {"Error": "States.TaskFailed"}}
    failure.pop("ocr_result")
    assert handler.lambda_handler(failure)["status"] == "SENT"
    assert handler.lambda_handler(failure)["status"] == "SKIPPED_DUPLICATE"
    assert len(messages) == 1


def test_transient_claim_write_failure_is_retried_not_swallowed(aws, event, monkeypatch):
    from botocore.exceptions import ClientError

    table, messages = aws
    real_resource = handler.boto3.resource
    state = {"failed": False}

    class FlakyTable:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def update_item(self, **kwargs):
            if not state["failed"]:
                state["failed"] = True
                raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "UpdateItem")
            return self._inner.update_item(**kwargs)

    class FlakyResource:
        def __init__(self, *args, **kwargs):
            self._inner = real_resource(*args, **kwargs)

        def Table(self, name):
            return FlakyTable(self._inner.Table(name))

    monkeypatch.setattr(handler.boto3, "resource", FlakyResource)
    with pytest.raises(handler.NotificationRetryableError):
        handler.lambda_handler(event)
    assert messages == [] and "notification_execution" not in table.get_item(Key=KEY)["Item"]
    assert handler.lambda_handler(event)["status"] == "SENT"
    assert len(messages) == 1


def test_throttling_with_failed_release_reports_failure_instead_of_useless_retry(aws, event, monkeypatch):
    """Không nhả được claim thì retry sẽ bị bỏ qua: trả FAILED_TO_SEND, giữ claim, không ném lỗi retry."""
    from botocore.exceptions import ClientError

    table, messages = aws
    real_resource = handler.boto3.resource

    class NoRelease:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def update_item(self, **kwargs):
            if kwargs["UpdateExpression"].startswith("REMOVE"):
                raise ClientError({"Error": {"Code": "InternalServerError"}}, "UpdateItem")
            return self._inner.update_item(**kwargs)

    monkeypatch.setattr(handler.boto3, "resource",
                        lambda *a, **k: type("R", (), {"Table": lambda self, n: NoRelease(real_resource(*a, **k).Table(n))})())
    with Stubber(handler.ses_client) as stubber:
        stubber.add_client_error("send_email", service_error_code="Throttling", http_status_code=429)
        result = handler.lambda_handler(event)
    assert result["status"] == "FAILED_TO_SEND" and result["claim_released"] is False
    assert table.get_item(Key=KEY)["Item"]["notification_execution"] == EXECUTION_ID
    assert messages == []


@pytest.mark.parametrize("write_before_error", [False, True])
def test_connection_error_during_claim_is_retried_and_sends_once(aws, event, monkeypatch, write_before_error):
    """Lỗi kết nối khi ghi claim pha 1 (trước hoặc sau khi DynamoDB đã ghi): retry vẫn gửi đúng 1 email."""
    from botocore.exceptions import EndpointConnectionError

    table, messages = aws
    real_resource = handler.boto3.resource
    state = {"done": False}

    class LostResponse:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def update_item(self, **kwargs):
            if not state["done"] and "notification_state = :claimed" in kwargs["UpdateExpression"]:
                state["done"] = True
                if write_before_error:
                    self._inner.update_item(**kwargs)
                raise EndpointConnectionError(endpoint_url="https://dynamodb")
            return self._inner.update_item(**kwargs)

    monkeypatch.setattr(handler.boto3, "resource",
                        lambda *a, **k: type("R", (), {"Table": lambda self, n: LostResponse(real_resource(*a, **k).Table(n))})())
    with pytest.raises(handler.NotificationRetryableError):
        handler.lambda_handler(event)
    assert messages == []
    assert handler.lambda_handler(event)["status"] == "SENT"
    assert handler.lambda_handler(event)["status"] == "SKIPPED_DUPLICATE"
    assert len(messages) == 1
    assert table.get_item(Key=KEY)["Item"]["notification_state"] == "SENT"


def test_phase_two_lost_response_is_confirmed_by_owner_and_sends_once(aws, event, monkeypatch):
    """DynamoDB đã ghi SENDING nhưng mất phản hồi: đọc lại thấy chính mình giữ chỗ thì vẫn gửi."""
    from types import SimpleNamespace

    from botocore.exceptions import ReadTimeoutError as DynamoTimeout

    table, messages = aws
    real_resource = handler.boto3.resource
    state = {"done": False}

    class LostPhaseTwo:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def update_item(self, **kwargs):
            result = self._inner.update_item(**kwargs)
            if not state["done"] and "notification_state = :sending" in kwargs["UpdateExpression"]:
                state["done"] = True
                raise DynamoTimeout(endpoint_url="https://dynamodb")
            return result

    monkeypatch.setattr(handler.boto3, "resource",
                        lambda *a, **k: type("R", (), {"Table": lambda self, n: LostPhaseTwo(real_resource(*a, **k).Table(n))})())
    context = SimpleNamespace(aws_request_id="req-1")
    assert handler.lambda_handler(event, context)["status"] == "SENT"
    assert len(messages) == 1
    row = table.get_item(Key=KEY)["Item"]
    assert (row["notification_state"], row["notification_owner"]) == ("SENT", "req-1")
    assert row["notification_message_id"]
    assert handler.lambda_handler(event, SimpleNamespace(aws_request_id="req-2"))["status"] == "SKIPPED_DUPLICATE"
    assert len(messages) == 1


def _wrap_table(monkeypatch, wrapper):
    real_resource = handler.boto3.resource
    monkeypatch.setattr(handler.boto3, "resource",
                        lambda *a, **k: type("R", (), {"Table": lambda self, n: wrapper(real_resource(*a, **k).Table(n))})())


@pytest.mark.parametrize("code,http_status", [("InternalFailure", 500), ("ServiceUnavailable", 503),
                                              ("SomethingNew", 502), ("Throttling", 503)])
def test_ses_server_error_keeps_claim_and_never_resends(aws, event, code, http_status):
    """SES lỗi 5xx có thể đã nhận mail: giữ claim, báo UNKNOWN_DELIVERY, lần replay không gửi lại."""
    table, messages = aws
    with Stubber(handler.ses_client) as stubber:
        stubber.add_client_error("send_email", service_error_code=code, http_status_code=http_status)
        assert handler.lambda_handler(event)["status"] == "UNKNOWN_DELIVERY"
    row = table.get_item(Key=KEY)["Item"]
    assert row["notification_state"] == "SENDING" and "notification_message_id" not in row
    assert handler.lambda_handler(event)["status"] == "UNKNOWN_DELIVERY"
    assert messages == []


def test_release_committed_but_response_lost_still_retries(aws, event, monkeypatch):
    """Lệnh nhả claim đã ghi nhưng mất phản hồi: đọc lại thấy đã nhả thì vẫn cho Step Functions thử lại."""
    table, messages = aws

    class LostRelease:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def update_item(self, **kwargs):
            result = self._inner.update_item(**kwargs)
            if kwargs["UpdateExpression"].startswith("REMOVE"):
                raise ReadTimeoutError(endpoint_url="https://dynamodb")
            return result

    _wrap_table(monkeypatch, LostRelease)
    with Stubber(handler.ses_client) as stubber:
        stubber.add_client_error("send_email", service_error_code="Throttling", http_status_code=400)
        with pytest.raises(handler.NotificationRetryableError):
            handler.lambda_handler(event)
    assert "notification_execution" not in table.get_item(Key=KEY)["Item"]
    assert handler.lambda_handler(event)["status"] == "SENT"
    assert len(messages) == 1


def test_legacy_claim_without_state_reports_unknown_delivery(aws, event):
    table, messages = aws
    table.put_item(Item={**KEY, "status": "SUCCEEDED", "sfn_execution_id": EXECUTION_ID,
                         "notification_execution": EXECUTION_ID})
    assert handler.lambda_handler(event)["status"] == "UNKNOWN_DELIVERY"
    assert messages == []


def test_unreadable_existing_claim_is_retried_not_skipped(aws, event, monkeypatch):
    table, messages = aws
    table.put_item(Item={**KEY, "status": "SUCCEEDED", "sfn_execution_id": EXECUTION_ID,
                         "notification_execution": EXECUTION_ID, "notification_state": "SENDING",
                         "notification_owner": "other"})

    class NoRead:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def get_item(self, **kwargs):
            if kwargs.get("ConsistentRead"):
                raise ReadTimeoutError(endpoint_url="https://dynamodb")
            return self._inner.get_item(**kwargs)

    _wrap_table(monkeypatch, NoRead)
    with pytest.raises(handler.NotificationRetryableError):
        handler.lambda_handler(event)
    assert messages == []


def test_ses_server_error_without_message_is_still_unknown_delivery(aws, event, monkeypatch):
    from botocore.exceptions import ClientError

    def broken(**kwargs):
        raise ClientError({"Error": {"Code": "503"}, "ResponseMetadata": {"HTTPStatusCode": 503}}, "SendEmail")

    monkeypatch.setattr(handler.ses_client, "send_email", broken)
    assert handler.lambda_handler(event)["status"] == "UNKNOWN_DELIVERY"
