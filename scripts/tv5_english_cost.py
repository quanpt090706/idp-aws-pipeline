"""Read aggregate dev activity during the December test. Billing opt-in only."""

import csv
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from botocore.config import Config
from tv5_measure import check, fns, s

base = Path("build/dec21")
dest = Path("docs/tv5/verification")
check()
data = json.loads((base / "submitted.json").read_text())
assert len(data["rows"]) == 20 and not data["pending"]
start = min(r["started"] for r in data["rows"])
end = max(r["end"] for r in data["rows"]) + 8


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc)


logs = s.client("logs")


def load(fn):
    values = []
    for page in logs.get_paginator("filter_log_events").paginate(
        logGroupName="/idp/dev/lambda/" + fn[8:],
        startTime=int(start * 1000),
        endTime=int(end * 1000),
        filterPattern='"REPORT RequestId"',
    ):
        for e in page["events"]:
            m = re.search(
                r"Duration: ([\d.]+) ms\s+Billed Duration: (\d+) ms\s+Memory Size: (\d+) MB\s+Max Memory Used: (\d+) MB",
                e["message"],
            )
            if m:
                values.append([float(m[1]), int(m[2]), int(m[3]), int(m[4])])
    gb = sum(r[1] * r[2] / 1024000 for r in values)
    return dict(
        function=fn[8:],
        calls=len(values),
        avg_ms=round(sum(r[0] for r in values) / len(values), 2) if values else None,
        gb_s=round(gb, 5),
        usd=round(gb * 0.0000166667 + len(values) * 0.0000002, 8),
    )


with ThreadPoolExecutor(4) as pool:
    rows = list(pool.map(load, fns))
with (dest / "lambda.csv").open("w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
cw = s.client("cloudwatch")
totals = {}
for m in cw.list_metrics(Namespace="AWS/Textract", MetricName="SuccessfulRequestCount")[
    "Metrics"
]:
    a = cw.get_metric_statistics(
        **m, StartTime=utc(start), EndTime=utc(end + 60), Period=60, Statistics=["Sum"]
    )
    totals[",".join(v["Value"] for v in m["Dimensions"])] = sum(
        v["Sum"] for v in a["Datapoints"]
    )
ecr = s.client("ecr")
images = ecr.describe_images(repositoryName="idp-dev-vi-ocr")["imageDetails"]
digest = Path("infra/vi_ocr.auto.tfvars").read_text().split('"')[1]
extra = dict(
    begin=utc(start).isoformat(),
    end=utc(end).isoformat(),
    metrics=totals,
    images=len(images),
    image_bytes=next(
        i["imageSizeInBytes"] for i in images if i["imageDigest"] == digest
    ),
    sum_image_bytes=sum(i["imageSizeInBytes"] for i in images),
    states=sum(r["states"] for r in data["rows"]),
)
print(extra)
(dest / "usage.json").write_text(json.dumps(extra, indent=2) + "\n")
print("Lambda", sum(r["usd"] for r in rows))
if sys.argv[1:] == ["--one-billing-query"]:
    bill = base / "billing.json"
    assert not bill.exists()
    client = s.client(
        "ce", region_name="us-east-1", config=Config(retries={"total_max_attempts": 1})
    )
    resp = client.get_cost_and_usage(
        TimePeriod={"Start": "2026-12-01", "End": "2026-12-21"},
        Granularity="MONTHLY",
        Metrics=["UnblendedCost"],
        GroupBy=[dict(Type="DIMENSION", Key=k) for k in ("SERVICE", "RECORD_TYPE")],
    )
    assert not resp.get("NextPageToken")
    v = resp["ResultsByTime"][0]
    v["as_of"] = utc(time.time()).isoformat()
    bill.write_text(json.dumps(v))
    print(
        v["Estimated"],
        [
            (g["Keys"], g["Metrics"]["UnblendedCost"]["Amount"])
            for g in v["Groups"]
            if g["Keys"][0] in ("Amazon Textract", "AWS Lambda")
        ],
    )
