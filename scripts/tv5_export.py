"""Aggregate only numerical/anonymous data from this dev session. Run offline."""

import collections
import csv
import datetime as dt
import json
import math
import statistics
from pathlib import Path

base = Path("build/bench")
out = Path("docs/tv5/measurements")
out.mkdir(exist_ok=True, parents=True)


def read(name):
    return json.loads((base / (name + ".json")).read_text())


def pct(xs, q):
    return sorted(xs)[math.ceil(len(xs) * q) - 1]


def write(name, rows):
    with (out / (name + ".csv")).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


before = read("before")
load = {}
for mode in ("load", "burst", "fault"):
    for f in sorted(base.glob(mode + "-*.json")):
        for k, v in json.loads(f.read_text()).items():
            assert k not in load
            load[k] = v
begin = min(v["begin"] for v in load.values())
end = max(r["end"] for v in load.values() for r in v["rows"])


def utc(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat(timespec="seconds")


def report(rows, name):
    data = []
    for fn, v in rows["lambda"].items():
        vals = [
            r
            for r in v["reports"]
            if name == "baseline" or begin * 1000 <= r[0] <= (end + 10) * 1000
        ]
        if not vals:
            continue
        durations = [r[1] for r in vals]
        data.append(
            dict(
                function=fn[8:],
                reports=len(vals),
                avg_ms=round(statistics.mean(durations), 2),
                p95_ms=pct(durations, 0.95),
                max_ms=max(durations),
                avg_billed_ms=round(statistics.mean(r[2] for r in vals), 2),
                memory_MiB="/".join(str(x) for x in sorted(set(r[3] for r in vals))),
                max_used_MiB=max(r[4] for r in vals),
                init_reports=sum(r[5] is not None for r in vals),
                GB_s=round(sum(r[2] * r[3] / 1024000 for r in vals), 4),
            )
        )
    write(name, data)
    print(
        name,
        sum(x["reports"] for x in data),
        "cost",
        sum(x["GB_s"] * 0.0000166667 + x["reports"] * 0.0000002 for x in data),
    )


report(before, "baseline")
if (base / "after.json").exists():
    report(read("after"), "during")
series = collections.defaultdict(list)
samples = []
for k, v in load.items():
    series[k.split("r")[0] if k.startswith("n") else k].append(v)
    for i, r in enumerate(v["rows"]):
        samples.append(
            dict(
                batch=k,
                index=i + 1,
                sample=r["sample"],
                started_utc=utc(r["started"]),
                client_queue_s=round(r["started"] - v["begin"], 3),
                post_to_put_s=round(r["put"] - r["started"], 3),
                post_to_observed_s=round(r["end"] - r["started"], 3),
                batch_to_observed_s=round(r["end"] - v["begin"], 3),
                status=r["status"],
                engine=r["engine"],
                reject=r["reason"],
            )
        )
write("requests", samples)


def summary(group, vs):
    allrows = [r for v in vs for r in v["rows"]]
    latency = [r["end"] - r["started"] for r in allrows]
    times = [v["elapsed"] for v in vs]
    c = collections.Counter(r["status"] for r in allrows)
    return dict(
        batch=group,
        window=vs[0]["limit"],
        runs=len(vs),
        total=len(allrows),
        success=c["SUCCEEDED"],
        review=c["NEEDS_REVIEW"],
        rejected=c["REJECTED"],
        failed=c["FAILED"],
        p50_s=round(pct(latency, 0.5), 2),
        p95_s=round(pct(latency, 0.95), 2),
        max_s=round(max(latency), 2),
        avg_batch_s=round(statistics.mean(times), 2),
        docs_min=round(60 * len(allrows) / sum(times), 2),
    )


totals = [summary(k, v) for k, v in series.items()]
write("batches", totals)
write("runs", [summary(k, [v]) for k, v in load.items()])
print(utc(begin), utc(end), len(samples))
if (base / "matches.json").exists():
    checks = read("matches")
    keys = ("vendor_name", "total_amount", "invoice_date")
    rows = []
    for sample in sorted({x["sample"] for x in checks}):
        group = [x for x in checks if x["sample"] == sample]
        rows.append(
            dict(
                sample=sample,
                uses=len(group),
                success=sum(x["status"] == "SUCCEEDED" for x in group),
                **{k: sum(x[k] for x in group) for k in keys},
                warnings="|".join(sorted({w for x in group for w in x["codes"]})),
            )
        )
    write("accuracy", rows)
    print(
        "auto mismatch",
        sum(r["status"] == "SUCCEEDED" and not all(r[k] for k in keys) for r in checks),
    )
write(
    "metrics",
    [
        dict(minute_utc=t, metric=k, value=v)
        for k, vs in read("metrics").items()
        for t, v in sorted(vs.items())
    ],
)

if (base / "histories.json").exists():
    write(
        "workflows",
        [
            dict(states=n, scheduled_lambda=cnt, seconds=elapsed)
            for n, cnt, elapsed in sorted(read("histories"))
        ],
    )
if (base / "recovery.json").exists():
    (out / "recovery.json").write_text(json.dumps(read("recovery"), indent=2) + "\n")
if (base / "price-list.json").exists():
    keep = {
        "APS1-" + k
        for k in (
            "StateTransition",
            "AsyncExpensePagesProcessed",
            "AsyncTablesPagesProcessed",
            "AsyncFormsPagesProcessed",
            "Request",
            "Lambda-GB-Second",
            "ApiGatewayHttpRequest",
            "CW:AlarmMonitorUsage",
            "DataProcessing-Bytes",
            "TimedStorage-ByteHrs",
            "ReadRequestUnits",
            "WriteRequestUnits",
            "Recipients",
            "Requests-Tier1",
            "Requests-Tier2",
        )
    }
    write(
        "prices",
        [
            dict(service=k, usage=usage, unit=unit, USD=price)
            for k, vs in read("price-list").items()
            for usage, unit, price, _ in vs
            if usage in keep
        ],
    )
