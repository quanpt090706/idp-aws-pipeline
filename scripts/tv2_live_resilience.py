"""Kiểm tra sự kiện trùng, retry và DLQ của ingestion trên AWS dev."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys
import time
import uuid

import boto3
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lambdas" / "workflow-starter"))
sys.path.insert(0, str(ROOT / "lambdas" / "validate"))
from app import Dependencies, INPUT_FIELDS, execution_arn, execution_name, parse_message  # noqa: E402
from messages import build_message, to_json, utc_now_iso  # noqa: E402
from repository import DocumentRepository  # noqa: E402

CORRUPT_PDF = b"%PDF-1.7\n%synthetic truncated body\n"
QUEUE_COUNTS = ("ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible",
                "ApproximateNumberOfMessagesDelayed")
TERMINAL_EXECUTIONS = {"SUCCEEDED", "FAILED", "TIMED_OUT", "ABORTED"}
TERMINAL_DOCUMENTS = {"SUCCEEDED", "NEEDS_REVIEW", "FAILED"}
DOCUMENT_FIELDS = {
    "document_type": "document_type", "file_name": "file_name", "s3_key": "key",
    "object_etag": "etag", "size_bytes": "size_bytes",
}


def describe_execution(sfn, arn):
    try:
        return sfn.describe_execution(executionArn=arn)
    except ClientError as error:
        if error.response["Error"]["Code"] != "ExecutionDoesNotExist":
            raise
        return None


def queue_count(sqs, url, fields=QUEUE_COUNTS):
    attrs = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=list(fields))["Attributes"]
    return sum(int(attrs[field]) for field in fields)


def poll_until(probe, timeout, *, sleep, monotonic):
    deadline = monotonic() + timeout
    while True:
        result = probe()
        if result:
            return result
        remaining = deadline - monotonic()
        if remaining <= 0:
            return None
        sleep(min(2, remaining))


def duplicate_s3(args, deps, s3, message, check, poll, sleep):
    user_id, document_id = message["user_id"], message["document_id"]
    key = DocumentRepository.key(user_id, document_id)
    repo = DocumentRepository(deps.table)
    arn = execution_arn(deps.state_machine_arn, execution_name(message))
    location = {"Bucket": message["bucket"], "Key": message["key"]}
    upload = {**location, "Body": CORRUPT_PDF, "ContentType": message["content_type"]}
    now = utc_now_iso()
    deps.table.put_item(Item={
        **key, "user_id": user_id, "document_id": document_id,
        "file_name": message["file_name"], "document_type": message["document_type"],
        "status": "UPLOAD_PENDING", "s3_key": message["key"], "created_at": now, "updated_at": now,
    }, ConditionExpression="attribute_not_exists(PK) AND attribute_not_exists(SK)")
    versions = set()

    def rejected_row():
        item = repo.get(user_id, document_id)
        if item and item.get("status") == "REJECTED" and item.get("reject_reason") == "PDF_CORRUPT":
            return item
        return None

    try:
        versions.add(s3.put_object(**upload).get("VersionId"))
        rejected = poll(rejected_row, args.timeout)
        if check("PDF hỏng bị từ chối với mã PDF_CORRUPT", rejected is not None):
            snapshot = deepcopy(rejected)
            versions.add(s3.put_object(**upload).get("VersionId"))
            sleep(args.settle)
            check("Hàng Documents giữ nguyên sau lần tải lên thứ hai", repo.get(user_id, document_id) == snapshot)
        check("Không có execution cho PDF hỏng", describe_execution(deps.sfn, arn) is None)
    finally:
        deleted = True
        for version in versions or {None}:
            try:
                extra = {"VersionId": version} if version is not None else {}
                s3.delete_object(**location, **extra)
            except Exception:
                deleted = False
        check("Đã dọn đối tượng S3 thử nghiệm", deleted)
        try:
            deps.table.delete_item(Key=key)
        except Exception:
            check("Đã dọn hàng Documents thử nghiệm", False)
        else:
            check("Đã dọn hàng Documents thử nghiệm", True)


def duplicate_sqs(args, deps, sqs, check, poll):
    arn = args.execution_arn
    previous = describe_execution(deps.sfn, arn)
    if not check("Execution tồn tại, đã kết thúc và có startDate", previous is not None
                 and previous.get("status") in TERMINAL_EXECUTIONS and previous.get("startDate") is not None):
        return
    if not check("Execution thuộc đúng state machine", previous.get("stateMachineArn") == deps.state_machine_arn):
        return
    try:
        payload = json.loads(previous.get("input", ""))
    except (TypeError, ValueError):
        payload = None
    # Starter so sánh input cũ với JSON chỉ chứa INPUT_FIELDS.
    if not check("Input execution khớp bộ trường của Starter",
                 isinstance(payload, dict) and payload.keys() == set(INPUT_FIELDS)):
        return
    body = to_json({**payload, "request_id": str(uuid.uuid4()), "queued_at": utc_now_iso()})
    try:
        parse_message(body, deps)
    except ValueError:
        check("Message gửi lại hợp lệ theo Starter", False)
        return
    check("Message gửi lại hợp lệ theo Starter", True)
    name = execution_name(payload)
    if not check("Tên và ARN execution khớp định danh của Starter",
                 previous.get("name") == name and arn == execution_arn(deps.state_machine_arn, name)):
        return

    repo = DocumentRepository(deps.table)
    user_id, document_id = payload["user_id"], payload["document_id"]
    row = repo.get(user_id, document_id)
    if not check("Hàng Documents tồn tại và đã ở trạng thái kết thúc",
                 row is not None and row.get("status") in TERMINAL_DOCUMENTS):
        return
    if not check("Hàng Documents khớp input execution",
                 all(row.get(field) == payload[source] for field, source in DOCUMENT_FIELDS.items())):
        return
    snapshot = deepcopy(row)
    previous_execution = (previous["startDate"], previous["status"])
    previous_dlq_count = queue_count(sqs, args.dlq_url)
    for _ in range(2):
        sqs.send_message(QueueUrl=args.queue_url, MessageBody=body)

    empty_polls = 0

    def drained():
        nonlocal empty_polls
        empty_polls = empty_polls + 1 if queue_count(sqs, args.queue_url) == 0 else 0
        return empty_polls >= 2

    check("Hàng đợi xử lý trống trong hai lần kiểm tra liên tiếp", poll(drained, args.timeout))
    check("Hàng Documents giữ nguyên", repo.get(user_id, document_id) == snapshot)
    current = describe_execution(deps.sfn, arn)
    check("startDate và trạng thái execution giữ nguyên",
          current is not None and (current.get("startDate"), current.get("status")) == previous_execution)
    check("Số message trong DLQ giữ nguyên", queue_count(sqs, args.dlq_url) == previous_dlq_count)


def dlq(args, deps, sqs, message, check, poll):
    if not check("DLQ trống trước khi gửi", queue_count(sqs, args.dlq_url, QUEUE_COUNTS[:2]) == 0):
        return
    repo = DocumentRepository(deps.table)
    if not check("Không có hàng Documents cho message thử nghiệm",
                 repo.get(message["user_id"], message["document_id"]) is None):
        return
    body = to_json(message)
    sqs.send_message(QueueUrl=args.queue_url, MessageBody=body)

    received = poll(lambda: sqs.receive_message(
        QueueUrl=args.dlq_url, MaxNumberOfMessages=1, WaitTimeSeconds=0,
        MessageSystemAttributeNames=["ApproximateReceiveCount"],
    ).get("Messages", []), args.timeout)
    if check("Đã nhận message từ DLQ", bool(received)):
        item = received[0]
        receipt = {"QueueUrl": args.dlq_url, "ReceiptHandle": item["ReceiptHandle"]}
        if check("Body trong DLQ giống hệt body đã gửi", item["Body"] == body):
            count = int(item["Attributes"]["ApproximateReceiveCount"])
            check("Đã ghi số lần nhận message thử nghiệm", count > 0, approximate_receive_count=count)
            sqs.delete_message(**receipt)
            check("Đã xóa message thử nghiệm khỏi DLQ", True)
        else:
            sqs.change_message_visibility(**receipt, VisibilityTimeout=0)
    arn = execution_arn(deps.state_machine_arn, execution_name(message))
    check("Không có execution cho message thử nghiệm", describe_execution(deps.sfn, arn) is None)


def run(args, report, check, *, sleep, monotonic):
    if not check("Đã xác nhận ghi vào môi trường dev (--confirm-dev-write)", args.confirm_dev_write):
        return
    if not check("Thời gian chờ hợp lệ", args.timeout > 0 and args.settle >= 0):
        return
    if args.mode == "duplicate-sqs" and not check("Đã cung cấp --execution-arn", bool(args.execution_arn)):
        return
    if args.mode != "duplicate-s3" and not check("Hàng đợi xử lý và DLQ có URL riêng",
                                                args.queue_url != args.dlq_url):
        return
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    account = session.client("sts").get_caller_identity()["Account"]
    if not check("Tài khoản STS khớp --expected-account", account == args.expected_account):
        return
    arn = execution_arn(args.state_machine_arn, "probe")
    if not check("State machine thuộc đúng vùng và tài khoản", arn.split(":")[3:5] == [args.region, account]):
        return

    deps = Dependencies(session.resource("dynamodb").Table(args.documents_table),
                        session.client("stepfunctions"), args.state_machine_arn, args.upload_bucket)

    def poll(probe, timeout):
        return poll_until(probe, timeout, sleep=sleep, monotonic=monotonic)

    if args.mode == "duplicate-sqs":
        duplicate_sqs(args, deps, session.client("sqs"), check, poll)
        return

    report["user_id"] = user_id = f'tv2-test-{report["run_id"]}'
    report["document_id"] = document_id = str(uuid.uuid4())
    file_name = "resilience.pdf"
    message = build_message(
        document_id=document_id, user_id=user_id, document_type="INVOICE", bucket=args.upload_bucket,
        key=f"{deps.upload_prefix}{user_id}/{document_id}/{file_name}", file_name=file_name,
        content_type="application/pdf", size_bytes=len(CORRUPT_PDF), etag=uuid.uuid4().hex,
        request_id=str(uuid.uuid4()),
    )
    if args.mode == "duplicate-s3":
        duplicate_s3(args, deps, session.client("s3"), message, check, poll, sleep)
    else:
        dlq(args, deps, session.client("sqs"), message, check, poll)


def main(argv=None, *, sleep=time.sleep, monotonic=time.monotonic):
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Chế độ dlq có thể kích hoạt cảnh báo DLQ hoặc Starter và gửi thông báo cho nhóm.",
    )
    parser.add_argument("mode", choices=("duplicate-s3", "duplicate-sqs", "dlq"))
    for name in ("expected-account", "region", "upload-bucket", "documents-table",
                 "queue-url", "dlq-url", "state-machine-arn"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--profile")
    parser.add_argument("--execution-arn", help="ARN của execution đã kết thúc cho duplicate-sqs.")
    parser.add_argument("--report", type=Path, help="Đường dẫn báo cáo JSON. Mặc định lưu trong build/tv2.")
    parser.add_argument("--confirm-dev-write", action="store_true", help="Xác nhận được phép ghi lên AWS dev.")
    parser.add_argument("--settle", type=int, default=20, help="Số giây chờ sau lần tải thứ hai, mặc định 20.")
    parser.add_argument("--timeout", type=int, help="Số giây chờ. Mặc định 1500 cho dlq, 180 cho chế độ khác.")
    args = parser.parse_args(argv)
    if args.timeout is None:
        args.timeout = 1500 if args.mode == "dlq" else 180

    run_id = uuid.uuid4().hex[:12]
    report = {"mode": args.mode, "run_id": run_id, "checks": []}
    path = args.report or ROOT / "build" / "tv2" / f"resilience-{run_id}.json"

    def check(label, passed, **details):
        passed = bool(passed)
        print(f'{"PASS" if passed else "FAIL"} {label}')
        report["checks"].append({"check": label, "passed": passed, **details})
        return passed

    try:
        run(args, report, check, sleep=sleep, monotonic=monotonic)
    except Exception as error:
        check("Hoàn tất thao tác kiểm tra", False, error_type=type(error).__name__)
    report["passed"] = all(item["passed"] for item in report["checks"])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        check("Lưu báo cáo JSON", False)
        return 1
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    sys.exit(main())
