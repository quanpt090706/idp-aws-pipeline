"""Read-only AWS dev measurements. Save numerical data only, never raw events."""

import datetime as dt
import json
import math
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

base = Path("build/bench")
base.mkdir(exist_ok=True, parents=True)
region = "ap-southeast-1"
tf = json.loads(Path("infra/terraform.tfstate").read_text())
out = {k: v["value"] for k, v in tf["outputs"].items()}
s = boto3.Session(profile_name="idp-dev", region_name=region)
account = out["step_functions_arn"].split(":")[4]


def check():
    if (
        s.client("sts").get_caller_identity()["Account"] != account
        or out["project_prefix"] != "idp-dev"
        or out["aws_region"] != region
    ):
        raise RuntimeError("Wrong target")


fns = [
    i["attributes"]["function_name"]
    for r in tf["resources"]
    if r["type"] == "aws_lambda_function"
    for i in r["instances"]
]


def pct(xs, q):
    return sorted(xs)[math.ceil(len(xs) * q) - 1] if xs else None


def collect(tag):
    check()
    end = dt.datetime.now(dt.timezone.utc)
    start = end - dt.timedelta(days=7)
    result = {"end": end.isoformat(), "start": start.isoformat()}
    logs = s.client("logs")
    lam = s.client("lambda")

    def one(fn):
        c = lam.get_function_configuration(FunctionName=fn)
        seen = set()
        data = []
        for group in ["/idp/dev/lambda/" + fn[8:], "/aws/lambda/" + fn]:
            try:
                for page in logs.get_paginator("filter_log_events").paginate(
                    logGroupName=group,
                    startTime=int(start.timestamp() * 1e3),
                    endTime=int(end.timestamp() * 1e3),
                    filterPattern='"REPORT RequestId"',
                ):
                    for e in page["events"]:
                        m = re.search(
                            r"REPORT RequestId: (\S+)\s+Duration: ([\d.]+) ms\s+Billed Duration: (\d+) ms\s+Memory Size: (\d+) MB\s+Max Memory Used: (\d+) MB",
                            e["message"],
                        )
                        if not m or m[1] in seen:
                            continue
                        seen.add(m[1])
                        init = re.search(r"Init Duration: ([\d.]+)", e["message"])
                        data.append(
                            [
                                e["timestamp"],
                                float(m[2]),
                                int(m[3]),
                                int(m[4]),
                                int(m[5]),
                                float(init[1]) if init else None,
                            ]
                        )
            except logs.exceptions.ResourceNotFoundException:
                pass
        print(fn, len(data), c["MemorySize"], flush=True)
        return {
            "reports": data,
            "memory": c["MemorySize"],
            "timeout": c["Timeout"],
            "deployed": c["LastModified"],
            "demo_email": bool(
                c.get("Environment", {})
                .get("Variables", {})
                .get("DEMO_NOTIFICATION_EMAIL")
            ),
        }

    result["quota"] = lam.get_account_settings()["AccountLimit"][
        "UnreservedConcurrentExecutions"
    ]
    print("quota", result["quota"], flush=True)
    with ThreadPoolExecutor(5) as pool:
        result["lambda"] = dict(zip(fns, pool.map(one, fns)))

    def save():
        (base / (tag + ".json")).write_text(json.dumps(result))

    save()

    def extra(name, fun):
        try:
            result[name] = fun()
        except ClientError as e:
            result[name] = e.response["Error"]["Code"]
        print(name, str(result[name])[:220], flush=True)
        save()

    def budget():
        client = s.client("budgets", region_name="us-east-1")
        b = client.describe_budget(AccountId=account, BudgetName="idp-monthly")[
            "Budget"
        ]
        return (
            {k: b[k]["Amount"] for k in ["BudgetLimit"]}
            | {k: v["Amount"] for k, v in b["CalculatedSpend"].items()}
            | {
                "actions": len(
                    client.describe_budget_actions_for_budget(
                        AccountId=account, BudgetName="idp-monthly"
                    )["Actions"]
                )
            }
        )

    extra("budget", budget)

    def ecr():
        repo = lam.get_function(FunctionName="idp-dev-vi-ocr")["Code"][
            "ResolvedImageUri"
        ].split("/", 1)[1]
        name, digest = repo.split("@")
        items = [
            i
            for page in s.client("ecr")
            .get_paginator("describe_images")
            .paginate(repositoryName=name)
            for i in page["imageDetails"]
        ]
        return {
            "images": len(items),
            "current_bytes": next(
                i["imageSizeInBytes"] for i in items if i["imageDigest"] == digest
            ),
            "sum_bytes_not_dedup": sum(i["imageSizeInBytes"] for i in items),
        }

    extra("ecr", ecr)
    for k in ["upload", "results"]:

        def sizes(k=k):
            arr = [
                i["Size"]
                for page in s.client("s3")
                .get_paginator("list_objects_v2")
                .paginate(Bucket=out["s3_" + k + "_bucket_name"])
                for i in page.get("Contents", [])
            ]
            return [len(arr), sum(arr)]

        extra(k, sizes)
    for k in ["documents", "job_callbacks"]:

        def sizes_table(k=k):
            t = s.client("dynamodb").describe_table(
                TableName=out["dynamodb_" + k + "_table_name"]
            )["Table"]
            return [t["ItemCount"], t["TableSizeBytes"]]

        extra(k, sizes_table)
    cw = s.client("cloudwatch")
    extra("dashboards", lambda: len(cw.list_dashboards().get("DashboardEntries", [])))
    extra("ses", lambda: s.client("ses").get_send_quota()["SentLast24Hours"])

    def metrics():
        queries = []
        for fn in fns:
            for metric, stat in [
                ("Invocations", "Sum"),
                ("Throttles", "Sum"),
                ("Errors", "Sum"),
                ("ConcurrentExecutions", "Maximum"),
            ]:
                queries.append(
                    (
                        fn + " " + metric,
                        "AWS/Lambda",
                        metric,
                        stat,
                        [dict(Name="FunctionName", Value=fn)],
                    )
                )
        for m in cw.list_metrics(
            Namespace="AWS/Textract", MetricName="SuccessfulRequestCount"
        )["Metrics"]:
            queries.append(
                (
                    "Textract " + ",".join(d["Value"] for d in m["Dimensions"]),
                    "AWS/Textract",
                    m["MetricName"],
                    "Sum",
                    m["Dimensions"],
                )
            )
        x = cw.get_metric_data(
            StartTime=start,
            EndTime=end,
            MetricDataQueries=[
                dict(
                    Id="m" + str(j),
                    MetricStat=dict(
                        Metric=dict(Namespace=ns, MetricName=m, Dimensions=d),
                        Period=86400,
                        Stat=st,
                    ),
                )
                for j, (_, ns, m, st, d) in enumerate(queries)
            ],
        )
        res = {}
        for row in x["MetricDataResults"]:
            label, _, _, st, _ = queries[int(row["Id"][1:])]
            res[label] = (
                (sum if st == "Sum" else max)(row["Values"]) if row["Values"] else None
            )
        return res

    extra("metrics", metrics)

    def histories():
        sf = s.client("stepfunctions")
        runs = sf.list_executions(
            stateMachineArn=out["step_functions_arn"], maxResults=25
        )["executions"]
        ret = []
        for r in runs:
            if r["startDate"] < start or "stopDate" not in r:
                continue
            events = sf.get_execution_history(
                executionArn=r["executionArn"],
                includeExecutionData=False,
                maxResults=1000,
            )["events"]
            ret.append(
                [
                    r["status"],
                    round((r["stopDate"] - r["startDate"]).total_seconds(), 3),
                    [
                        e["stateEnteredEventDetails"]["name"]
                        for e in events
                        if "stateEnteredEventDetails" in e
                    ],
                ]
            )
        return ret

    if tag == "before":
        extra("history", histories)


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("before", "after"):
        sys.exit("Choose before or after")
    if (base / (sys.argv[1] + ".json")).exists():
        sys.exit(
            "Snapshot exists. Archive build/bench before starting a new measurement."
        )
    collect(sys.argv[1])
