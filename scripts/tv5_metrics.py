"""One-minute aggregate series for the dev benchmark. No document identifiers."""

from tv5_measure import base, check, dt, fns, json, out, s

check()
cw = s.client("cloudwatch")
runs = [
    v
    for prefix in ("load", "burst", "fault")
    for f in base.glob(prefix + "-*.json")
    for v in json.loads(f.read_text()).values()
]
begin = min(v["begin"] for v in runs)
end = max(i["end"] for v in runs for i in v["rows"])
q = []
names = []


def metric(name, service, m, stat, **dims):
    names.append(name)
    q.append(
        dict(
            Id="q" + str(len(q)),
            MetricStat=dict(
                Metric=dict(
                    Namespace="AWS/" + service,
                    MetricName=m,
                    Dimensions=[dict(Name=k, Value=v) for k, v in dims.items()],
                ),
                Period=60,
                Stat=stat,
            ),
        )
    )


for fn in fns:
    for m in ("ConcurrentExecutions", "Invocations", "Throttles", "Errors"):
        metric(
            fn[8:] + " " + m,
            "Lambda",
            m,
            "Maximum" if m == "ConcurrentExecutions" else "Sum",
            FunctionName=fn,
        )
for k in ("processing_queue", "dlq", "validate_failures"):
    for m in (
        "ApproximateNumberOfMessagesVisible",
        "ApproximateNumberOfMessagesNotVisible",
        "ApproximateAgeOfOldestMessage",
    ):
        metric(k + " " + m, "SQS", m, "Maximum", QueueName=out["sqs_" + k + "_name"])
for m in (
    "ExecutionsStarted",
    "ExecutionsSucceeded",
    "ExecutionsFailed",
    "ExecutionsTimedOut",
    "ExecutionThrottled",
):
    metric(m, "States", m, "Sum", StateMachineArn=out["step_functions_arn"])
resp = cw.get_metric_data(
    MetricDataQueries=q,
    StartTime=dt.datetime.fromtimestamp(begin, dt.timezone.utc),
    EndTime=dt.datetime.fromtimestamp(end + 60, dt.timezone.utc),
)
data = {}
for x in resp["MetricDataResults"]:
    assert x["StatusCode"] == "Complete"
    label = names[int(x["Id"][1:])]
    data[label] = {t.isoformat(): v for t, v in zip(x["Timestamps"], x["Values"])}
    if any(x["Values"]):
        print(
            label,
            max(x["Values"])
            if q[int(x["Id"][1:])]["MetricStat"]["Stat"] == "Maximum"
            else sum(x["Values"]),
        )
(base / "metrics.json").write_text(json.dumps(data))
d = json.loads(cw.get_dashboard(DashboardName="idp-dev-pipeline")["DashboardBody"])
print(len(d["widgets"]), "widgets")
