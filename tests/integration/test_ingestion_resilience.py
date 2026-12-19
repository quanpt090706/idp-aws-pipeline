"""TV2: sự kiện trùng, retry và DLQ chạy trên Moto (không cần tài khoản AWS).

Mục tiêu: một tài liệu chỉ có đúng một Step Functions execution (một lần gọi Textract),
dù S3 event bị gửi lặp, Lambda Validate chết giữa chừng hay SQS giao message nhiều lần.
"""
import json

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

import app
import handler
from config import Settings
from helpers import PDF_BYTES, make_s3_event
from repository import DocumentRepository
from s3_event import parse_s3_event

REGION = "ap-southeast-1"
BUCKET = "idp-resilience-test"
USER = "test-user"


@pytest.fixture
def pipeline():
    with mock_aws():
        s3 = boto3.client("s3", region_name=REGION)
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION})
        table = boto3.resource("dynamodb", region_name=REGION).create_table(
            TableName="Documents", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                  {"AttributeName": "SK", "AttributeType": "S"}],
        )
        sqs = boto3.client("sqs", region_name=REGION)
        dlq_url = sqs.create_queue(QueueName="processing-dlq")["QueueUrl"]
        dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
        # Giống infra/sqs.tf: maxReceiveCount = 5.
        queue_url = sqs.create_queue(QueueName="processing", Attributes={
            "RedrivePolicy": json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": "5"}),
        })["QueueUrl"]
        sfn = boto3.client("stepfunctions", region_name=REGION)
        machine_arn = sfn.create_state_machine(
            name="tv2-resilience", type="STANDARD",
            definition=json.dumps({"StartAt": "Accept", "States": {"Accept": {"Type": "Pass", "End": True}}}),
            roleArn="arn:aws:iam::123456789012:role/test-role",
        )["stateMachineArn"]
        settings = Settings("Documents", queue_url, upload_bucket=BUCKET, queue_delay_seconds=0)
        validate = handler.Dependencies(settings, s3, sqs, DocumentRepository(table))
        starter = app.Dependencies(table, sfn, machine_arn, BUCKET)
        yield {"validate": validate, "starter": starter, "sqs": sqs, "queue": queue_url,
               "dlq": dlq_url, "sfn": sfn, "machine": machine_arn, "table": table, "s3": s3}


def _upload(env, document_id):
    key = f"uploads/{USER}/{document_id}/hoa-don.pdf"
    env["table"].put_item(Item={
        "PK": f"USER#{USER}", "SK": f"DOC#{document_id}", "user_id": USER, "document_id": document_id,
        "file_name": "hoa-don.pdf", "document_type": "INVOICE", "status": "UPLOAD_PENDING",
    })
    etag = env["s3"].put_object(Bucket=BUCKET, Key=key, Body=PDF_BYTES,
                                ContentType="application/pdf")["ETag"].strip('"')
    return parse_s3_event(make_s3_event(BUCKET, key, len(PDF_BYTES), etag=etag))[0]


def _receive(env, queue="queue"):
    return env["sqs"].receive_message(
        QueueUrl=env[queue], MaxNumberOfMessages=10, VisibilityTimeout=0,
        AttributeNames=["ApproximateReceiveCount"],
    ).get("Messages", [])


def _executions(env):
    listed = env["sfn"].list_executions(stateMachineArn=env["machine"])["executions"]
    return [env["sfn"].describe_execution(executionArn=e["executionArn"]) for e in listed]


def _status(env, document_id):
    return env["table"].get_item(Key={"PK": f"USER#{USER}", "SK": f"DOC#{document_id}"})["Item"]["status"]


def test_validate_crash_after_send_is_retried_and_started_once(pipeline, monkeypatch):
    """Lambda chết sau SendMessage, trước khi ghi QUEUED: message đến sớm phải được retry."""
    env = pipeline
    obj = _upload(env, "doc-crash")
    real_mark = env["validate"].repo.mark_queued

    def crash_once(*args, **kwargs):
        monkeypatch.setattr(env["validate"].repo, "mark_queued", real_mark)
        raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "UpdateItem")

    monkeypatch.setattr(env["validate"].repo, "mark_queued", crash_once)
    with pytest.raises(ClientError):
        handler.process_object(obj, env["validate"], "first-try")
    assert _status(env, "doc-crash") == "UPLOAD_PENDING"

    early = _receive(env)
    assert len(early) == 1
    with pytest.raises(app.NotReadyError):  # Starter chưa thấy QUEUED -> để SQS giao lại
        app.process_message(early[0]["Body"], env["starter"])

    assert handler.process_object(obj, env["validate"], "async-retry") == "QUEUED"
    messages = _receive(env)
    assert len(messages) == 2  # message cũ (giao lại) + message của lần retry
    outcomes = [app.process_message(m["Body"], env["starter"]) for m in messages]
    # StartExecution cùng tên + cùng input là idempotent (AWS trả lại execution đang chạy),
    # nên lần thứ hai có thể là STARTED hoặc DUPLICATE; điều bắt buộc là chỉ có 1 execution.
    assert outcomes[0] == "STARTED" and outcomes[1] in {"STARTED", "DUPLICATE"}
    assert len(_executions(env)) == 1


def test_two_concurrent_validations_start_one_execution(pipeline, monkeypatch):
    """Hai lần giao S3 event chạy song song: cả hai đọc UPLOAD_PENDING và cùng gửi SQS."""
    env = pipeline
    obj = _upload(env, "doc-race")
    real_mark = env["validate"].repo.mark_queued
    second = {}

    def interleave(*args, **kwargs):
        monkeypatch.setattr(env["validate"].repo, "mark_queued", real_mark)
        second["outcome"] = handler.process_object(obj, env["validate"], "parallel")
        return real_mark(*args, **kwargs)

    monkeypatch.setattr(env["validate"].repo, "mark_queued", interleave)
    first = handler.process_object(obj, env["validate"], "first")
    assert sorted([first, second["outcome"]]) == ["DUPLICATE", "QUEUED"]

    messages = _receive(env)
    assert len(messages) == 2
    outcomes = [app.process_message(m["Body"], env["starter"]) for m in messages]
    # StartExecution cùng tên + cùng input là idempotent (AWS trả lại execution đang chạy),
    # nên lần thứ hai có thể là STARTED hoặc DUPLICATE; điều bắt buộc là chỉ có 1 execution.
    assert outcomes[0] == "STARTED" and outcomes[1] in {"STARTED", "DUPLICATE"}
    assert len(_executions(env)) == 1


def test_failing_message_goes_to_dlq_after_five_receives_and_redrive_starts_once(pipeline, monkeypatch):
    env = pipeline
    for document_id in ("doc-ok", "doc-bad"):
        assert handler.process_object(_upload(env, document_id), env["validate"], "r") == "QUEUED"
    monkeypatch.setattr(app, "get_dependencies", lambda: env["starter"])
    real_start = env["sfn"].start_execution

    def deny_bad(**kwargs):
        if json.loads(kwargs["input"])["document_id"] == "doc-bad":
            raise ClientError({"Error": {"Code": "AccessDeniedException"}}, "StartExecution")
        return real_start(**kwargs)

    monkeypatch.setattr(env["sfn"], "start_execution", deny_bad)

    receive_counts = []
    for _ in range(10):  # mô phỏng event source mapping của Lambda
        batch = _receive(env)
        if not batch:
            break
        result = app.lambda_handler(
            {"Records": [{"messageId": m["MessageId"], "body": m["Body"]} for m in batch]}, None)
        failed = {f["itemIdentifier"] for f in result["batchItemFailures"]}
        for message in batch:
            if message["MessageId"] in failed:
                receive_counts.append(int(message["Attributes"]["ApproximateReceiveCount"]))
            else:  # ReportBatchItemFailures: chỉ message thành công bị xóa
                env["sqs"].delete_message(QueueUrl=env["queue"], ReceiptHandle=message["ReceiptHandle"])

    assert receive_counts == [1, 2, 3, 4, 5]
    assert _receive(env) == []
    dead = _receive(env, "dlq")
    assert [json.loads(m["Body"])["document_id"] for m in dead] == ["doc-bad"]
    assert [json.loads(e["input"])["document_id"] for e in _executions(env)] == ["doc-ok"]

    # Sửa nguyên nhân rồi redrive: gửi lại đúng body cũ, chỉ tạo đúng 1 execution mới.
    monkeypatch.setattr(env["sfn"], "start_execution", real_start)
    env["sqs"].send_message(QueueUrl=env["queue"], MessageBody=dead[0]["Body"])
    env["sqs"].delete_message(QueueUrl=env["dlq"], ReceiptHandle=dead[0]["ReceiptHandle"])
    redriven = _receive(env)
    assert app.process_message(redriven[0]["Body"], env["starter"]) == "STARTED"
    assert app.process_message(redriven[0]["Body"], env["starter"]) in {"STARTED", "DUPLICATE"}
    assert sorted(json.loads(e["input"])["document_id"] for e in _executions(env)) == ["doc-bad", "doc-ok"]
