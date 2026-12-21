"""Read back only this run's results. Store boolean matches, no document IDs."""

import unicodedata
from collections import Counter
from pathlib import Path

from tv5_measure import base, check, json, out, s

check()
gt = {
    r["id"]: r["fields"]
    for r in json.loads(
        Path("tests/samples/ocr/benchmark_vi/ground_truth.json").read_text()
    )["samples"]
}
db = s.client("dynamodb")
name = out["dynamodb_documents_table_name"]


def norm(v):
    return " ".join(unicodedata.normalize("NFC", str(v)).lower().split())


checks = []
for prefix in ("load", "burst", "fault"):
    for f in base.glob(prefix + "-*.json"):
        for label, run in json.loads(f.read_text()).items():
            sub = run["user"]
            for offset in range(0, len(run["rows"]), 50):
                subset = run["rows"][offset : offset + 50]
                keys = [
                    {"PK": {"S": "USER#" + sub}, "SK": {"S": "DOC#" + r["doc"]}}
                    for r in subset
                ]
                data = db.batch_get_item(
                    RequestItems={
                        name: dict(
                            Keys=keys,
                            ConsistentRead=True,
                            ProjectionExpression="SK, extracted, warnings, notification_state, sfn_execution_id, #st, s3_result_key",
                            ExpressionAttributeNames={"#st": "status"},
                        )
                    }
                )
                assert not data.get("UnprocessedKeys")
                by_id = {x["SK"]["S"][4:]: x for x in data["Responses"][name]}
                for r in subset:
                    item = by_id[r["doc"]]
                    assert (
                        item["status"]["S"] == r["status"]
                        and "notification_state" not in item
                    )
                    if r["status"] == "REJECTED":
                        assert "sfn_execution_id" not in item
                        continue
                    assert (
                        item["sfn_execution_id"]["S"] == r["execution"]
                        and item["s3_result_key"]["S"]
                    )
                    vals = json.loads(item["extracted"]["S"])
                    expected = gt[r["sample"]]
                    chk = {
                        k: norm(vals.get(k)) == norm(expected[k])
                        for k in ["vendor_name", "invoice_date", "total_amount"]
                    }
                    chk["total_amount"] = str(vals.get("total_amount")).removesuffix(
                        ".0"
                    ) == str(expected["total_amount"]).removesuffix(".0")
                    checks.append(
                        dict(
                            batch=label,
                            sample=r["sample"],
                            status=r["status"],
                            codes=[
                                w["code"] for w in json.loads(item["warnings"]["S"])
                            ],
                            **chk,
                        )
                    )
print(len(checks), Counter(w for c in checks for w in c["codes"]))
(base / "matches.json").write_text(json.dumps(checks))
