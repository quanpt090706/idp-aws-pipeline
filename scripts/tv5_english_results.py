"""Verify the synthetic English run against DynamoDB, Step Functions and S3. No writes to AWS."""

import csv
import json
import math
import statistics
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from tv5_measure import check, out, s

base = Path("build/dec21")
report = Path("docs/tv5/verification")
truth = json.loads(Path("tests/samples/ocr/tv5_english/truth.json").read_text())


def canonical(value):
    if isinstance(value, str):
        return " ".join(unicodedata.normalize("NFC", value).casefold().split())
    return value


def compare(fields, expected):
    scores = {}
    for key, val in expected.items():
        if key == "subjects":
            rows = fields.get(key) or []
            scores["subject_count"] = len(rows) == len(val)
            for col in ["code", "name", "credits", "score"]:
                scores["subject_" + col] = (
                    sorted(str(canonical(r.get(col))) for r in rows)
                    == sorted(str(canonical(r[col])) for r in val)
                    if col == "code"
                    else len(rows) == len(val)
                    and all(
                        any(
                            item.get("code") == r["code"]
                            and canonical(item.get(col)) == canonical(r[col])
                            for item in rows
                        )
                        for r in val
                    )
                )
        else:
            scores[key] = canonical(fields.get(key)) == canonical(val)
    return scores


def inspect(row):
    k = row["sample"]
    item = db.get_item(
        TableName=out["dynamodb_documents_table_name"],
        Key={"PK": {"S": "USER#" + run["sub"]}, "SK": {"S": "DOC#" + row["doc"]}},
        ConsistentRead=True,
    )["Item"]
    assert (
        item["sfn_execution_id"]["S"] == row["execution"]
        and "notification_state" not in item
    )
    assert item["ocr_engine"]["S"] == "TEXTRACT"
    key = item["s3_result_key"]["S"]
    assert key.startswith("user_id=" + run["sub"] + "/") and key.endswith(
        row["doc"] + ".json"
    )
    raw = json.load(
        s3.get_object(Bucket=out["s3_results_bucket_name"], Key=key)["Body"]
    )
    kind = truth[k]["kind"]
    assert raw.get("ExpenseDocuments" if kind == "INVOICE" else "Blocks")
    assert raw.get("JobStatus") == "SUCCEEDED"
    pages = raw.get("DocumentMetadata", {}).get("Pages")
    assert pages == 1
    fields = json.loads(item["extracted"]["S"])
    flags = compare(fields, truth[k]["expected"])
    events = sf.get_execution_history(
        executionArn=row["execution"], includeExecutionData=False
    )["events"]
    entered = {
        e["stateEnteredEventDetails"]["name"]: e["timestamp"]
        for e in events
        if "stateEnteredEventDetails" in e
    }
    state = (
        "WaitForTextract"
        + ("Invoice" if kind == "INVOICE" else "Transcript")
        + "Analysis"
    )
    assert events[-1]["type"] == "ExecutionSucceeded" and not any(
        "Notification" in n for n in entered
    )
    return dict(
        sample=k,
        form=truth[k]["format"],
        pages=pages,
        status=item["status"]["S"],
        submitted_utc=datetime.fromtimestamp(row["started"], timezone.utc).isoformat(
            timespec="seconds"
        ),
        end_to_end_s=round(row["end"] - row["started"], 3),
        workflow_s=round(
            (events[-1]["timestamp"] - events[0]["timestamp"]).total_seconds(), 3
        ),
        callback_s=round(
            (entered["EvaluateExtractionResult"] - entered[state]).total_seconds(), 3
        ),
        warnings="|".join(
            sorted({w["code"] for w in json.loads(item["warnings"]["S"])})
        ),
        correct=all(flags.values()),
        **flags,
    )


if __name__ == "__main__":
    check()
    run = json.loads((base / "submitted.json").read_text())
    assert (
        not run["pending"]
        and len(run["rows"]) == 20
        and {r["sample"] for r in run["rows"]} == set(truth)
    )
    db = s.client("dynamodb")
    sf = s.client("stepfunctions")
    s3 = s.client("s3")
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(inspect, run["rows"]))
    report.mkdir(exist_ok=True, parents=True)
    for kind in ["invoice", "transcript"]:
        rows = [r for r in results if r["sample"].startswith(kind)]
        with (report / (kind + ".csv")).open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        for key in ("end_to_end_s", "workflow_s", "callback_s"):
            a = sorted(r[key] for r in rows)
            print(
                kind, key, round(statistics.mean(a), 3), a[math.ceil(0.95 * len(a)) - 1]
            )
        print(
            {
                k: sum(r[k] for r in rows)
                for k, v in rows[0].items()
                if isinstance(v, bool)
            }
        )
