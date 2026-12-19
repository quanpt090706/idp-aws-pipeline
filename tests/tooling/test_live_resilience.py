"""Kiểm tra CLI resilience bằng Moto và dịch vụ giả, không gọi AWS thật."""
import json
import re
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, call
from uuid import UUID

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

import app as starter
import handler as validate
from config import Settings
from repository import DocumentRepository
from s3_event import S3Object
from scripts import tv2_live_resilience as live

ACCOUNT = "123456789012"
REGION = "us-east-1"
BUCKET = "resilience-test-bucket"
MACHINE = f"arn:aws:states:{REGION}:{ACCOUNT}:stateMachine:resilience"
PRIVATE_FILE = "hóa-đơn-riêng.pdf"
PRIVATE_EMAIL = "private@example.test"


def missing_execution():
    return ClientError({"Error": {"Code": "ExecutionDoesNotExist"}}, "DescribeExecution")


@pytest.fixture
def env(tmp_path, monkeypatch):
    state = SimpleNamespace(sts=Mock(), table=Mock(), s3=Mock(), sqs=Mock(), sfn=Mock(),
                            session=Mock(), now=0, tick=lambda: None)
    state.sts.get_caller_identity.return_value = {"Account": ACCOUNT}
    state.session.client.side_effect = lambda name: getattr(state, {"stepfunctions": "sfn"}.get(name, name))
    state.session.resource.return_value.Table.side_effect = lambda _: state.table
    state.table.get_item.return_value = {}
    state.sfn.describe_execution.side_effect = missing_execution()
    state.sqs.get_queue_attributes.return_value = {"Attributes": dict.fromkeys(live.QUEUE_COUNTS, "0")}
    state.sqs.receive_message.return_value = {}
    state.queue, state.dlq = "processing-url", "dlq-url"
    state.sleep = Mock()

    def advance(seconds):
        state.now += seconds
        state.tick()

    state.sleep.side_effect = advance
    state.session_factory = Mock(return_value=state.session)
    monkeypatch.setattr(live.boto3, "Session", state.session_factory)

    def run(mode, *extra, confirm=True):
        path = tmp_path / "báo-cáo.json"
        args = [
            mode, "--expected-account", ACCOUNT, "--region", REGION, "--upload-bucket", BUCKET,
            "--documents-table", "Documents", "--queue-url", state.queue, "--dlq-url", state.dlq,
            "--state-machine-arn", MACHINE, "--report", str(path), "--timeout", "16",
        ]
        if confirm:
            args.append("--confirm-dev-write")
        code = live.main([*args, *extra], sleep=state.sleep, monotonic=lambda: state.now)
        saved = path.read_text(encoding="utf-8")
        assert PRIVATE_FILE not in saved and PRIVATE_EMAIL not in saved
        report = json.loads(saved)
        assert report["passed"] is (code == 0)
        state.sfn.start_execution.assert_not_called()
        return code, report

    state.run = run
    return state


def assert_no_writes(env):
    env.sqs.send_message.assert_not_called()
    env.sqs.delete_message.assert_not_called()
    env.sqs.change_message_visibility.assert_not_called()
    env.table.put_item.assert_not_called()
    env.table.update_item.assert_not_called()
    env.table.delete_item.assert_not_called()
    env.s3.put_object.assert_not_called()
    env.s3.delete_object.assert_not_called()


@pytest.mark.parametrize("mode", ["duplicate-s3", "duplicate-sqs", "dlq"])
def test_confirmation_is_required(env, mode, capsys):
    assert env.run(mode, confirm=False)[0] == 1
    env.session_factory.assert_not_called()
    assert_no_writes(env)
    assert "FAIL Đã xác nhận ghi" in capsys.readouterr().out


def test_account_mismatch_stops_after_sts(env):
    env.sts.get_caller_identity.return_value = {"Account": "999999999999"}
    assert env.run("duplicate-s3", "--profile", "dev")[0] == 1
    env.session_factory.assert_called_once_with(profile_name="dev", region_name=REGION)
    assert env.session.client.call_args_list == [call("sts")]
    env.session.resource.assert_not_called()
    assert_no_writes(env)


def test_duplicate_sqs_requires_execution_arn(env):
    assert env.run("duplicate-sqs")[0] == 1
    env.session_factory.assert_not_called()
    assert_no_writes(env)


@pytest.mark.parametrize("extra", [
    ("--timeout", "0"), ("--settle", "-1"),
    ("--state-machine-arn", MACHINE.replace(ACCOUNT, "999999999999")),
    ("--dlq-url", "processing-url"),
])
def test_invalid_configuration_refuses_before_resource_access(env, extra):
    assert env.run("dlq", *extra)[0] == 1
    env.session.resource.assert_not_called()
    assert_no_writes(env)


def test_help_mentions_team_alarm(env, capsys):
    with pytest.raises(SystemExit) as error:
        live.main(["--help"])
    assert error.value.code == 0
    assert "cảnh báo DLQ hoặc Starter" in capsys.readouterr().out
    env.session_factory.assert_not_called()


@pytest.fixture
def s3_ingestion(env):
    with mock_aws():
        session = boto3.session.Session(region_name=REGION)
        s3 = session.client("s3")
        s3.create_bucket(Bucket=BUCKET)
        table = session.resource("dynamodb").create_table(
            TableName="Documents", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                  {"AttributeName": "SK", "AttributeType": "S"}],
        )
        env.s3, env.table = Mock(wraps=s3), Mock(wraps=table)
        settings = Settings("Documents", env.queue, upload_bucket=BUCKET)
        deps = validate.Dependencies(settings, s3, env.sqs, DocumentRepository(table))
        env.outcomes = []

        def upload(**kwargs):
            obj = s3.put_object(**kwargs)
            event = S3Object(kwargs["Bucket"], kwargs["Key"], len(kwargs["Body"]),
                             obj["ETag"].strip('"'), "ObjectCreated:Put")
            env.outcomes.append(validate.process_object(event, deps, "fake-request"))
            return obj

        env.s3.put_object.side_effect = upload
        yield env


@pytest.mark.parametrize("fail", [False, True])
def test_duplicate_s3_replays_same_invalid_upload(s3_ingestion, fail):
    env = s3_ingestion
    if fail:
        def mutate_row():
            row = env.table.scan()["Items"][0]
            env.table.put_item(Item={**row, "updated_at": "unexpected-change"})

        env.tick = mutate_row
    code, report = env.run("duplicate-s3")
    assert code == int(fail)
    assert env.outcomes == ["REJECTED", "DUPLICATE"]
    assert env.s3.put_object.call_count == 2
    assert env.s3.put_object.call_args_list[0] == env.s3.put_object.call_args_list[1]
    assert env.now == 20
    assert re.fullmatch(r"tv2-test-[0-9a-f]{12}", report["user_id"])
    arn = live.execution_arn(MACHINE, live.execution_name({
        "user_id": report["user_id"], "document_id": report["document_id"], "attempt": 1,
    }))
    env.sfn.describe_execution.assert_called_once_with(executionArn=arn)
    env.sqs.send_message.assert_not_called()
    assert env.table.scan()["Items"] == []
    assert env.s3.list_objects_v2(Bucket=BUCKET)["KeyCount"] == 0


def test_duplicate_s3_cleans_up_after_exception(s3_ingestion):
    env = s3_ingestion
    env.sleep.side_effect = RuntimeError(f"{PRIVATE_FILE} {PRIVATE_EMAIL}")
    assert env.run("duplicate-s3")[0] == 1
    assert env.outcomes == ["REJECTED", "DUPLICATE"]
    assert env.table.scan()["Items"] == []
    assert env.s3.list_objects_v2(Bucket=BUCKET)["KeyCount"] == 0


@pytest.fixture
def finished(env):
    payload = {
        "schema_version": "1.0", "document_id": "existing-document", "user_id": "existing-user",
        "document_type": "INVOICE", "bucket": BUCKET, "key": f"uploads/existing-user/existing-document/{PRIVATE_FILE}",
        "file_name": PRIVATE_FILE, "content_type": "application/pdf", "size_bytes": 100,
        "etag": "existing-etag", "attempt": 1,
    }
    name = live.execution_name(payload)
    env.payload = payload
    env.arn = live.execution_arn(MACHINE, name)
    env.execution = {
        "startDate": datetime(2026, 12, 19, tzinfo=timezone.utc), "status": "SUCCEEDED",
        "stateMachineArn": MACHINE, "name": name, "input": json.dumps(payload),
    }
    env.sfn.describe_execution.side_effect = lambda executionArn: dict(env.execution)
    env.row = {
        "status": "SUCCEEDED", "document_type": "INVOICE", "file_name": PRIVATE_FILE,
        "s3_key": payload["key"], "object_etag": "existing-etag", "size_bytes": 100, "owner_email": PRIVATE_EMAIL,
    }
    env.table.get_item.side_effect = lambda **kwargs: {"Item": env.row}
    return env


@pytest.mark.parametrize("field,bad", [
    ("status", "RUNNING"), ("status", "PENDING_REDRIVE"), ("startDate", None),
    ("stateMachineArn", MACHINE + "-other"), ("name", "different"),
    ("input", "{invalid"), ("input", "[]"), ("input", "{}"),
])
def test_duplicate_sqs_refuses_invalid_execution(finished, field, bad):
    finished.execution[field] = bad
    assert finished.run("duplicate-sqs", "--execution-arn", finished.arn)[0] == 1
    assert_no_writes(finished)


@pytest.mark.parametrize("scenario", ["missing", "noncanonical_arn", "missing_input_field", "invalid_message"])
def test_duplicate_sqs_other_execution_guards(finished, scenario):
    if scenario == "missing":
        finished.sfn.describe_execution.side_effect = missing_execution()
    elif scenario == "noncanonical_arn":
        finished.arn += "-other"
    else:
        if scenario == "missing_input_field":
            finished.payload.pop("etag")
        else:
            finished.payload["content_type"] = "image/png"
        finished.execution["input"] = json.dumps(finished.payload)
    assert finished.run("duplicate-sqs", "--execution-arn", finished.arn)[0] == 1
    assert_no_writes(finished)


@pytest.mark.parametrize("field,bad", [
    ("status", "QUEUED"), ("status", "UPLOAD_PENDING"), ("status", "PROCESSING"),
    ("document_type", "TRANSCRIPT"), ("file_name", "other.pdf"), ("s3_key", "wrong-key"),
    ("object_etag", "wrong-etag"), ("size_bytes", 101),
])
def test_duplicate_sqs_refuses_wrong_row_with_zero_sends(finished, field, bad):
    finished.row[field] = bad
    assert finished.run("duplicate-sqs", "--execution-arn", finished.arn)[0] == 1
    assert_no_writes(finished)


def test_duplicate_sqs_refuses_missing_row(finished):
    finished.table.get_item.side_effect = None
    assert finished.run("duplicate-sqs", "--execution-arn", finished.arn)[0] == 1
    assert_no_writes(finished)


@pytest.mark.parametrize("failure", [None, "row", "execution", "dlq", "timeout"])
def test_duplicate_sqs_checks_drain_and_unchanged_state(finished, failure):
    env = finished
    deps = starter.Dependencies(env.table, env.sfn, MACHINE, BUCKET)
    outcomes = []

    def replay(QueueUrl, MessageBody):
        assert QueueUrl == env.queue
        outcomes.append(starter.process_message(MessageBody, deps))

    def tick():
        if failure == "row":
            env.row["updated_at"] = "unexpected-change"
        if failure == "execution":
            env.execution["status"] = "FAILED"

    source_counts = iter([(0, 0, 1), (0, 0, 0), (0, 1, 0), (0, 0, 0), (0, 0, 0)])

    def queue_attrs(QueueUrl, AttributeNames):
        if QueueUrl == env.queue:
            counts = (1, 0, 0) if failure == "timeout" else next(source_counts)
        else:
            counts = (int(failure == "dlq" and env.now > 0), 0, 0)
        assert AttributeNames == list(live.QUEUE_COUNTS)
        return {"Attributes": dict(zip(AttributeNames, map(str, counts)))}

    env.tick = tick
    env.sqs.send_message.side_effect = replay
    env.sqs.get_queue_attributes.side_effect = queue_attrs
    code, _ = env.run("duplicate-sqs", "--execution-arn", env.arn)
    assert code == int(failure is not None)
    assert outcomes == ["DUPLICATE", "DUPLICATE"]
    assert env.now == (16 if failure == "timeout" else 8)
    first, second = env.sqs.send_message.call_args_list
    assert first == second
    payload = json.loads(first.kwargs["MessageBody"])
    assert UUID(payload.pop("request_id")).version == 4
    datetime.strptime(payload.pop("queued_at"), "%Y-%m-%dT%H:%M:%SZ")
    assert payload == env.payload
    env.table.put_item.assert_not_called()
    env.table.delete_item.assert_not_called()
    env.table.update_item.assert_not_called()
    assert env.s3.mock_calls == []
    env.sqs.receive_message.assert_not_called()


@pytest.mark.parametrize("attribute", live.QUEUE_COUNTS[:2])
def test_dlq_refuses_existing_messages(env, attribute):
    env.sqs.get_queue_attributes.return_value["Attributes"][attribute] = "1"
    assert env.run("dlq")[0] == 1
    assert_no_writes(env)
    env.sqs.receive_message.assert_not_called()


def test_dlq_refuses_document_collision(env):
    env.table.get_item.return_value = {"Item": {"status": "QUEUED"}}
    assert env.run("dlq")[0] == 1
    assert_no_writes(env)


def test_dlq_retries_and_removes_only_its_own_message(env):
    with mock_aws():
        sqs = boto3.session.Session(region_name=REGION).client("sqs")
        env.dlq = sqs.create_queue(QueueName="dlq")["QueueUrl"]
        dlq_arn = sqs.get_queue_attributes(QueueUrl=env.dlq, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
        env.queue = sqs.create_queue(QueueName="processing", Attributes={
            "RedrivePolicy": json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": "5"}),
        })["QueueUrl"]
        env.sqs = Mock(wraps=sqs)
        deps = starter.Dependencies(env.table, env.sfn, MACHINE, BUCKET)
        retries = []

        def retry():
            for item in sqs.receive_message(QueueUrl=env.queue, VisibilityTimeout=0,
                                            MessageSystemAttributeNames=["ApproximateReceiveCount"]).get("Messages", []):
                with pytest.raises(starter.NotReadyError):
                    starter.process_message(item["Body"], deps)
                retries.append(int(item["Attributes"]["ApproximateReceiveCount"]))

        env.tick = retry
        code, report = env.run("dlq")
        assert code == 0
        assert retries == [1, 2, 3, 4, 5]
        env.sqs.send_message.assert_called_once()
        env.sqs.delete_message.assert_called_once()
        assert env.sqs.delete_message.call_args.kwargs["QueueUrl"] == env.dlq
        assert any(item.get("approximate_receive_count", 0) > 0 for item in report["checks"])
        assert live.queue_count(sqs, env.dlq) == 0


def test_foreign_dlq_message_is_made_visible_and_never_deleted(env, capsys):
    env.sqs.receive_message.return_value = {"Messages": [
        {"Body": f"{PRIVATE_FILE} {PRIVATE_EMAIL}", "ReceiptHandle": "foreign"},
    ]}
    assert env.run("dlq")[0] == 1
    env.sqs.delete_message.assert_not_called()
    env.sqs.change_message_visibility.assert_called_once_with(
        QueueUrl=env.dlq, ReceiptHandle="foreign", VisibilityTimeout=0,
    )
    out = capsys.readouterr().out
    assert "FAIL Body trong DLQ" in out
    assert PRIVATE_FILE not in out and PRIVATE_EMAIL not in out


def test_dlq_retains_receive_count_when_deletion_fails(env):
    def receive(**kwargs):
        return {"Messages": [{
            "Body": env.sqs.send_message.call_args.kwargs["MessageBody"],
            "ReceiptHandle": "own-message",
            "Attributes": {"ApproximateReceiveCount": "6"},
        }]}

    env.sqs.receive_message.side_effect = receive
    env.sqs.delete_message.side_effect = RuntimeError(PRIVATE_EMAIL)
    code, report = env.run("dlq")
    assert code == 1
    assert [item["approximate_receive_count"] for item in report["checks"]
            if "approximate_receive_count" in item] == [6]


def test_dlq_timeout_fails_without_deleting_any_message(env):
    assert env.run("dlq", "--timeout", "3")[0] == 1
    assert env.now == 3
    env.sqs.delete_message.assert_not_called()
