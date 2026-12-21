from collections import Counter

from tv5_measure import ThreadPoolExecutor, base, check, json, out, s, tf

check()
assert not (base / "workflow-private.json").exists()
sf = s.client("stepfunctions")
orig = json.loads(
    next(
        r["instances"][0]["attributes"]["definition"]
        for r in tf["resources"]
        if r["type"] == "aws_sfn_state_machine" and r["name"] == "pipeline"
    )
)
assert (
    json.loads(
        sf.describe_state_machine(stateMachineArn=out["step_functions_arn"])[
            "definition"
        ]
    )
    == orig
)
runs = [
    v
    for prefix in ("load", "burst", "fault")
    for f in base.glob(prefix + "-*.json")
    for v in json.loads(f.read_text()).values()
]
rows = [r for v in runs for r in v["rows"]]
assert len(set(r["doc"] for r in rows)) == len(rows)
execs = {r["execution"] for r in rows if r["execution"]}
assert len(execs) == sum(r["status"] in ("NEEDS_REVIEW", "SUCCEEDED") for r in rows)


def inspect(arn):
    hist = sf.get_execution_history(
        executionArn=arn, includeExecutionData=False, maxResults=1000
    )
    ev = hist["events"]
    assert not hist.get("nextToken")
    names = [
        e["stateEnteredEventDetails"]["name"]
        for e in ev
        if "stateEnteredEventDetails" in e
    ]
    assert (
        ev[-1]["type"] == "ExecutionSucceeded"
        and names.count("BenchInspectInvoice") == 1
        and not any("Notification" in n or "Textract" in n for n in names)
    )
    return (
        len(names),
        sum(e["type"] == "LambdaFunctionScheduled" for e in ev),
        round((ev[-1]["timestamp"] - ev[0]["timestamp"]).total_seconds(), 3),
    )


with ThreadPoolExecutor(5) as pool:
    info = list(pool.map(inspect, execs))
print(
    "Original workflow verified. Executions, transitions and Lambda counts",
    len(info),
    Counter((x[0], x[1]) for x in info),
)
(base / "histories.json").write_text(json.dumps(info))
