from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from unittest.mock import Mock

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws


ROOT = Path(__file__).resolve().parents[2]
HANDLER_PATH = ROOT / "lambdas" / "start-job" / "handler.py"


def load_handler():
    specification = importlib.util.spec_from_file_location(
        "tv3_start_job_handler", HANDLER_PATH
    )
    module = importlib.util.module_from_spec(specification)
    assert specification and specification.loader
    specification.loader.exec_module(module)
    return module


class FakeTextract:
    def __init__(self):
        self.expense_calls = []
        self.document_calls = []
        self.jobs = {}

    def start_expense_analysis(self, **arguments):
        self.expense_calls.append(arguments)
        return self._start_job("expense", arguments["ClientRequestToken"])

    def start_document_analysis(self, **arguments):
        self.document_calls.append(arguments)
        return self._start_job("document", arguments["ClientRequestToken"])

    def _start_job(self, job_type, token):
        job_id = self.jobs.setdefault(token, f"{job_type}-job-{len(self.jobs) + 1}")
        return {"JobId": job_id}


class FakeDynamoDB:
    def __init__(self):
        self.put_calls = []

    def put_item(self, **arguments):
        self.put_calls.append(arguments)
        return {}


@pytest.fixture
def configured_environment(monkeypatch):
    monkeypatch.setenv("SNS_TOPIC_ARN", "arn:aws:sns:ap-southeast-1:123:textract")
    monkeypatch.setenv("TEXTRACT_ROLE_ARN", "arn:aws:iam::123:role/textract")
    monkeypatch.setenv("JOB_CALLBACKS_TABLE", "job-callbacks")


@pytest.fixture
def callback_clients(monkeypatch, configured_environment):
    handler = load_handler()
    textract = FakeTextract()
    with mock_aws():
        dynamodb = boto3.client("dynamodb", region_name="ap-southeast-1")
        dynamodb.create_table(
            TableName="job-callbacks",
            KeySchema=[{"AttributeName": "job_id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "job_id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        clients = {"textract": textract, "dynamodb": dynamodb}
        monkeypatch.setattr(handler, "_client", clients.__getitem__)
        yield handler, textract, dynamodb


def request(document_type="INVOICE"):
    return {
        "document_id": "doc-001",
        "user_id": "user-001",
        "document_type": document_type,
        "bucket": "upload-bucket",
        "key": "uploads/user-001/doc-001.pdf",
        "attempt": 1,
        "task_token": "secret-step-functions-token",
    }


def test_invoice_starts_expense_job_and_saves_callback(
    monkeypatch, configured_environment
):
    handler = load_handler()
    textract = FakeTextract()
    dynamodb = FakeDynamoDB()
    clients = {"textract": textract, "dynamodb": dynamodb}
    monkeypatch.setattr(handler, "_client", clients.__getitem__)
    monkeypatch.setattr(handler.time, "time", lambda: 1_700_000_000)

    result = handler.lambda_handler(request(), None)

    assert result == {
        "job_id": "expense-job-1",
        "document_id": "doc-001",
        "document_type": "INVOICE",
        "status": "PROCESSING",
    }
    assert len(textract.expense_calls) == 1
    arguments = textract.expense_calls[0]
    assert arguments["DocumentLocation"]["S3Object"] == {
        "Bucket": "upload-bucket",
        "Name": "uploads/user-001/doc-001.pdf",
    }
    assert len(arguments["ClientRequestToken"]) == 64
    assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", arguments["ClientRequestToken"])
    assert arguments["NotificationChannel"]["SNSTopicArn"].endswith("textract")

    stored = dynamodb.put_calls[0]
    assert stored["TableName"] == "job-callbacks"
    assert stored["Item"]["job_id"] == {"S": "expense-job-1"}
    assert stored["Item"]["task_token"] == {
        "S": "secret-step-functions-token"
    }
    assert stored["Item"]["ttl"] == {
        "N": str(1_700_000_000 + handler.CALLBACK_TTL_SECONDS)
    }


def test_transcript_starts_table_and_form_analysis(
    monkeypatch, configured_environment
):
    handler = load_handler()
    textract = FakeTextract()
    dynamodb = FakeDynamoDB()
    clients = {"textract": textract, "dynamodb": dynamodb}
    monkeypatch.setattr(handler, "_client", clients.__getitem__)

    result = handler.lambda_handler(request("TRANSCRIPT"), None)

    assert result["job_id"] == "document-job-1"
    assert not textract.expense_calls
    assert textract.document_calls[0]["FeatureTypes"] == ["TABLES", "FORMS"]


def test_request_token_is_stable_for_step_function_retry():
    handler = load_handler()
    first = handler._validated_request(request())
    second = handler._validated_request(request())

    assert handler._request_token(first) == handler._request_token(second)


def test_retry_after_callback_write_failure_reuses_textract_job(
    monkeypatch, callback_clients
):
    handler, textract, dynamodb = callback_clients
    event = request()
    failed_put = Mock(
        side_effect=ClientError(
            {"Error": {"Code": "InternalServerError", "Message": "write failed"}},
            "PutItem",
        )
    )
    with monkeypatch.context() as patch:
        patch.setattr(dynamodb, "put_item", failed_put)
        with pytest.raises(ClientError, match="write failed"):
            handler.lambda_handler(event, None)

    failed_put.assert_called_once()
    job_key = {"job_id": failed_put.call_args.kwargs["Item"]["job_id"]}
    assert "Item" not in dynamodb.get_item(TableName="job-callbacks", Key=job_key)

    result = handler.lambda_handler({**event, "task_token": "retry-token"}, None)

    first_call, retry_call = textract.expense_calls
    assert retry_call["ClientRequestToken"] == first_call["ClientRequestToken"]
    assert result["job_id"] == job_key["job_id"]["S"]
    stored = dynamodb.get_item(TableName="job-callbacks", Key=job_key)["Item"]
    assert stored["task_token"] == {"S": "retry-token"}


def test_retry_refreshes_task_token_on_existing_callback(callback_clients):
    handler, _, dynamodb = callback_clients
    event = request()
    first = handler.lambda_handler(event, None)

    retry = handler.lambda_handler({**event, "task_token": "retry-token"}, None)

    assert retry == first
    key = {"job_id": {"S": first["job_id"]}}
    stored = dynamodb.get_item(TableName="job-callbacks", Key=key)["Item"]
    assert stored["task_token"] == {"S": "retry-token"}


def test_replay_preserves_completed_callback(callback_clients):
    handler, _, dynamodb = callback_clients
    event = request()
    first = handler.lambda_handler(event, None)
    key = {"job_id": {"S": first["job_id"]}}
    completed = dynamodb.get_item(TableName="job-callbacks", Key=key)["Item"]
    completed.update({
        "callback_status": {"S": "COMPLETED"},
        "result_status": {"S": "SUCCEEDED"},
        "result_s3_key": {"S": "user_id=user-001/doc-001.json"},
        "completed_at": {"S": "2026-12-18T00:00:00+00:00"},
    })
    dynamodb.put_item(TableName="job-callbacks", Item=completed)

    with pytest.raises(handler.TextractCallbackAlreadyConsumed):
        handler.lambda_handler({**event, "task_token": "replay-token"}, None)

    # Bản ghi hoàn tất được giữ nguyên; lỗi có tên riêng để Catch ghi FAILED ngay.
    assert dynamodb.get_item(TableName="job-callbacks", Key=key)["Item"] == completed


def test_same_document_id_uses_distinct_tokens_for_each_user(callback_clients):
    handler, textract, _ = callback_clients
    event = request()
    other_user = {**event, "user_id": "user-002", "key": "uploads/user-002/doc-001.pdf"}

    first = handler.lambda_handler(event, None)
    second = handler.lambda_handler(other_user, None)

    first_call, second_call = textract.expense_calls
    assert first_call["ClientRequestToken"] != second_call["ClientRequestToken"]
    assert first["job_id"] != second["job_id"]


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("bucket", ""),
        ("document_type", "OTHER"),
        ("task_token", None),
        ("attempt", 0),
    ],
)
def test_invalid_step_functions_input_is_rejected(field_name, value):
    handler = load_handler()
    event = request()
    event[field_name] = value

    with pytest.raises(ValueError):
        handler._validated_request(event)


def test_missing_runtime_configuration_is_reported(monkeypatch):
    handler = load_handler()
    for name in ("SNS_TOPIC_ARN", "TEXTRACT_ROLE_ARN", "JOB_CALLBACKS_TABLE"):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(RuntimeError, match="JOB_CALLBACKS_TABLE"):
        handler._settings()
