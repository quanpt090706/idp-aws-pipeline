"""Dev only, run from repo root. Throttle admission, never change SES recipients."""

import argparse
import collections
import copy
import os
import secrets
import time
from contextlib import contextmanager
from urllib.parse import urlparse

import pymupdf
import requests
from pycognito import Cognito
from tv5_measure import Path, ThreadPoolExecutor, base, check, json, out, s, tf

arn = out["step_functions_arn"]
table = out["dynamodb_documents_table_name"]
fixtures = Path("tests/samples/ocr/benchmark_vi")
sf = s.client("stepfunctions")
db = s.client("dynamodb")
sqs = s.client("sqs")
checkpoint = base / "workflow-private.json"
terminal = {"SUCCEEDED", "NEEDS_REVIEW", "FAILED", "REJECTED"}


def definition():
    return json.loads(sf.describe_state_machine(stateMachineArn=arn)["definition"])


def guarded(original, sub):
    # Only the temporary account takes this copy. No calls to SES or Textract.
    doc = copy.deepcopy(original)
    states = doc["States"]
    copies = [
        "InspectInvoice",
        "RouteInvoice",
        "EvaluateExtractionResult",
        "DefaultSuccessWarnings",
        "UpdateStatusSucceeded",
        "UpdateStatusNeedsReview",
        "HandleUnexpectedOcrStatus",
        "HandleFailure",
    ]
    remap = {name: "Bench" + name for name in copies}
    remap.update(
        SendCompletionNotification="WorkflowSucceeded",
        SendFailureNotification="WorkflowFailed",
        WaitForTextractInvoiceAnalysis="BenchHandleUnexpectedOcrStatus",
    )
    for name in copies:
        v = copy.deepcopy(states[name])
        for obj in [v] + v.get("Choices", []) + v.get("Catch", []):
            for k in ("Next", "Default"):
                if k in obj:
                    obj[k] = remap.get(obj[k], obj[k])
        states[remap[name]] = v
    states["RouteByDocumentType"]["Choices"].insert(
        0, dict(Variable="$.user_id", StringEquals=sub, Next="BenchInspectInvoice")
    )
    # Also cover DynamoDB failure before routing.
    states["HandleFailure"]["Next"] = "CheckFailureRecipient"
    states["CheckFailureRecipient"] = dict(
        Type="Choice",
        Choices=[dict(Variable="$.user_id", StringEquals=sub, Next="WorkflowFailed")],
        Default="SendFailureNotification",
    )
    return doc


def set_def(v, raw=None):
    sf.update_state_machine(stateMachineArn=arn, definition=raw or json.dumps(v))
    for _ in range(20):
        time.sleep(2)
        if definition() == v:
            return
    raise RuntimeError("Definition not propagated")


def restore():
    cp = json.loads(checkpoint.read_text())
    assert cp["arn"] == arn
    now = definition()
    if now != cp["orig"]:
        if now != cp["temp"]:
            raise RuntimeError("Concurrent update, review manually")
        set_def(cp["orig"], cp["raw"])
    assert definition() == cp["orig"]
    checkpoint.unlink()
    print("Restored original workflow", flush=True)


@contextmanager
def branch(sub, guard=guarded):
    raw = sf.describe_state_machine(stateMachineArn=arn)["definition"]
    original = json.loads(raw)
    tfdef = next(
        r["instances"][0]["attributes"]["definition"]
        for r in tf["resources"]
        if r["type"] == "aws_sfn_state_machine" and r["name"] == "pipeline"
    )
    assert original == json.loads(tfdef)
    temp = guard(original, sub)
    status = sf.validate_state_machine_definition(definition=json.dumps(temp))
    if status["result"] != "OK":
        raise RuntimeError(str(status["diagnostics"])[:250])
    with checkpoint.open("x") as f:
        json.dump(dict(arn=arn, orig=original, temp=temp, raw=raw), f)
    try:
        set_def(temp)
        time.sleep(15)
        yield
    finally:
        restore()


@contextmanager
def identity():
    pool = next(
        r["instances"][0]["attributes"]["id"]
        for r in tf["resources"]
        if r["type"] == "aws_cognito_user_pool" and r["name"] == "frontend"
    )
    idp = s.client("cognito-idp")
    email = "tv5-load-" + secrets.token_hex(10) + "@example.invalid"
    password = secrets.token_urlsafe(26) + "aS!1"
    user = idp.admin_create_user(
        UserPoolId=pool,
        Username=email,
        MessageAction="SUPPRESS",
        UserAttributes=[
            dict(Name="email", Value=email),
            dict(Name="email_verified", Value="true"),
        ],
    )["User"]
    try:
        idp.admin_set_user_password(
            UserPoolId=pool,
            Username=user["Username"],
            Password=password,
            Permanent=True,
        )
        auth = Cognito(pool, out["tv1_cognito_client_id"], username=email, session=s)
        auth.authenticate(password)
        sub = next(i["Value"] for i in user["Attributes"] if i["Name"] == "sub")
        yield sub, auth.id_token
    finally:
        idp.admin_delete_user(UserPoolId=pool, Username=user["Username"])
        print("Removed test identity", flush=True)


def samples():
    data = json.loads((fixtures / "ground_truth.json").read_text())["samples"]
    imgs = [
        (r["id"], (fixtures / r["image"]).read_bytes(), "jpg")
        for r in data
        if r["quality"] == "scan"
    ]
    assert imgs and all(b.startswith(b"\xff\xd8") for _, b, _ in imgs)
    with pymupdf.open() as doc:
        doc.new_page().insert_text((40, 40), "Synthetic file")
        locked = doc.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="test", owner_pw="owner"
        )
    errors = [
        ("corrupt", b"%PDF-1.7\ninvalid\n", "pdf"),
        ("locked", locked, "pdf"),
        ("mismatch", imgs[0][1], "pdf"),
        ("empty", b"", "pdf"),
    ]
    return imgs, errors


def counts():
    return [
        sum(
            map(
                int,
                sqs.get_queue_attributes(
                    QueueUrl=out["sqs_" + q + "_url"],
                    AttributeNames=[
                        "ApproximateNumberOfMessages",
                        "ApproximateNumberOfMessagesDelayed",
                        "ApproximateNumberOfMessagesNotVisible",
                    ],
                )["Attributes"].values(),
            )
        )
        for q in ("processing_queue", "dlq", "validate_failures")
    ]


def batch(sub, token, label, items, limit, *, english_type=None):
    begin = time.time()

    def one(pair):
        i, (sample, body, ext) = pair
        t = time.time()
        obj = dict(
            file_name=f"tv5-{label}-{i}-{sample}.{ext}",
            content_type="image/jpeg" if ext == "jpg" else "application/pdf",
            document_type=english_type or "INVOICE",
            language="en" if english_type else "vi",
            date_order="AUTO" if english_type else "DMY",
        )
        resp = requests.post(
            out["tv1_api_url"] + "/documents",
            headers={"Authorization": "Bearer " + token},
            json=obj,
            timeout=30,
            allow_redirects=False,
        )
        if resp.status_code != 201:
            raise RuntimeError("API " + str(resp.status_code))
        item = resp.json()
        target = urlparse(item["upload_url"])
        assert (
            target.scheme == "https"
            and target.hostname.startswith(out["s3_upload_bucket_name"] + ".s3.")
            and target.hostname.endswith(".amazonaws.com")
        )
        did = item["document"]["document_id"]
        put = requests.put(
            item["upload_url"],
            headers=item["upload_headers"],
            data=body,
            timeout=45,
            allow_redirects=False,
        )
        if put.status_code != 200:
            raise RuntimeError("S3 " + str(put.status_code))
        uploaded = time.time()
        key = {"PK": {"S": "USER#" + sub}, "SK": {"S": "DOC#" + did}}
        while time.time() - uploaded < (1300 if english_type else 400):
            time.sleep(1.5)
            row = db.get_item(
                TableName=table,
                Key=key,
                ConsistentRead=True,
                ProjectionExpression="#st, reject_reason, ocr_engine, sfn_execution_id, notification_state",
                ExpressionAttributeNames={"#st": "status"},
            )["Item"]
            status = row["status"]["S"]
            if status in terminal:
                break
        end = time.time()
        assert "notification_state" not in row
        return dict(
            sample=sample,
            started=t,
            put=uploaded,
            end=end,
            status=status,
            engine=row.get("ocr_engine", {}).get("S"),
            reason=row.get("reject_reason", {}).get("S"),
            execution=row.get("sfn_execution_id", {}).get("S"),
            doc=did,
        )

    rows = []
    with ThreadPoolExecutor(limit) as pool:
        for j, row in enumerate(pool.map(one, enumerate(items))):
            rows.append(row)
            if j % 5 == 0:
                print(
                    label,
                    j + 1,
                    row["status"],
                    round(row["end"] - row["started"], 1),
                    flush=True,
                )
    elapsed = max(r["end"] for r in rows) - begin
    print(
        label,
        len(rows),
        collections.Counter(r["status"] for r in rows),
        round(elapsed, 2),
        flush=True,
    )
    return {"begin": begin, "elapsed": elapsed, "limit": limit, "rows": rows}


def live(mode):
    imgs, errors = samples()
    assert not checkpoint.exists()
    assert (
        s.client("lambda").get_account_settings()["AccountLimit"][
            "UnreservedConcurrentExecutions"
        ]
        >= 10
    )
    print("initial queue counts", counts(), flush=True)
    assert not any(counts())
    assert not sf.list_executions(
        stateMachineArn=arn, statusFilter="RUNNING", maxResults=1
    )["executions"]
    runs = {}
    path = base / (mode + "-" + secrets.token_hex(3) + ".json")
    print(path, flush=True)
    with identity() as (sub, token), branch(sub):

        def run(label, items, limit):
            assert definition() == json.loads(checkpoint.read_text())["temp"]
            result = batch(sub, token, label, items, limit)
            runs[label] = result
            result["user"] = sub
            path.write_text(json.dumps(runs))
            rows = result["rows"]
            if any(
                r["status"] not in ("SUCCEEDED", "NEEDS_REVIEW", "REJECTED")
                for r in rows
            ):
                raise RuntimeError("Stopped on failure")
            if len(set(r["doc"] for r in rows)) != len(rows):
                raise RuntimeError("Duplicate document")
            if any(counts()[1:]):
                raise RuntimeError("Check DLQ")
            if max(r["end"] - r["started"] for r in rows) > 220:
                raise RuntimeError("Latency cap")
            if len(runs) == 1:
                for r in rows:
                    if r["execution"]:
                        hist = sf.get_execution_history(
                            executionArn=r["execution"], includeExecutionData=False
                        )["events"]
                        names = [
                            e["stateEnteredEventDetails"]["name"]
                            for e in hist
                            if "stateEnteredEventDetails" in e
                        ]
                        assert "BenchInspectInvoice" in names and not any(
                            "Notification" in n or "Textract" in n for n in names
                        )
                        break

        if mode == "load":
            for n in (1, 5, 10, 20):
                for repeat in range(3):
                    run(
                        f"n{n}r{repeat + 1}",
                        [imgs[i % len(imgs)] for i in range(n)],
                        min(n, 6),
                    )
        elif mode == "burst":
            run("burst50", [imgs[i % len(imgs)] for i in range(50)], 6)
        elif mode == "fault":
            run("mixed", [imgs[0], *errors, imgs[-1]], 3)
        time.sleep(3)
        print("final queue counts", counts(), flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    a = argparse.ArgumentParser()
    a.add_argument("mode", choices=["fixtures", "load", "burst", "fault", "restore"])
    a.add_argument("--confirm-dev-write", action="store_true")
    args = a.parse_args()
    if args.mode == "fixtures":
        print([len(x) for x in samples()])
    else:
        if not args.confirm_dev_write or not __debug__:
            a.error("Requires --confirm-dev-write and Python assertions")
        check()
        if args.mode == "restore":
            restore()
        else:
            live(args.mode)
