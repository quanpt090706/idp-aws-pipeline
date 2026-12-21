"""Explicit opt-in experiment. Prevent repeat submissions and skip SES for this temporary user only."""

import copy
import json
import os
import sys
import time
from pathlib import Path

import pymupdf
from tv5_load import (
    arn,
    batch,
    branch,
    check,
    checkpoint,
    counts,
    definition,
    identity,
    sf,
)
from tv5_measure import tf

base = Path("build/dec21")
samples = Path("tests/samples/ocr/tv5_english")
private = base / "submitted.json"


def no_mail(original, sub):
    temp = copy.deepcopy(original)
    states = temp["States"]
    for suffix, dest in [
        ("Completion", "WorkflowSucceeded"),
        ("Failure", "WorkflowFailed"),
    ]:
        old = "Send" + suffix + "Notification"
        new = "Check" + suffix + "Recipient"
        for state in list(states.values()):
            if state.get("Next") == old:
                state["Next"] = new
        states[new] = dict(
            Type="Choice",
            Choices=[dict(Variable="$.user_id", StringEquals=sub, Next=dest)],
            Default=old,
        )
    return temp


def run():
    if not __debug__ or sys.argv[1:] != ["--confirm-20-pages"]:
        raise SystemExit("Explicit confirmation needed")
    check()
    assert not any(counts()) and not checkpoint.exists() and not private.exists()
    assert not sf.list_executions(stateMachineArn=arn, statusFilter="RUNNING")[
        "executions"
    ]
    truth = json.loads((samples / "truth.json").read_text())
    assert len(truth) == 20
    for kind in ("invoice", "transcript"):
        for i in range(1, 11):
            k = f"{kind}-{i:02d}"
            assert truth[k]["kind"] == kind.upper()
            with pymupdf.open(samples / (k + ".pdf")) as d:
                assert len(d) == 1
    os.umask(0o077)
    base.mkdir(exist_ok=True, parents=True)
    with identity() as (sub, token), branch(sub, no_mail):
        plan = json.loads(checkpoint.read_text())["temp"]
        data = dict(sub=sub, rows=[], pending=[], began=time.time())
        with private.open("x") as f:
            json.dump(data, f)
        for lo, hi in [(1, 1), (2, 4), (5, 7), (8, 10)]:
            for kind in ("invoice", "transcript"):
                assert definition() == plan
                keys = [f"{kind}-{i:02d}" for i in range(lo, hi + 1)]
                data["pending"] = keys
                private.write_text(json.dumps(data))
                items = [
                    (k, (samples / (k + ".pdf")).read_bytes(), "pdf") for k in keys
                ]
                group = batch(sub, token, "en", items, 2, english_type=kind.upper())
                data["rows"] += group["rows"]
                data["pending"] = []
                private.write_text(json.dumps(data))
                for r in group["rows"]:
                    assert (
                        r["status"] in ("SUCCEEDED", "NEEDS_REVIEW")
                        and r["engine"] == "TEXTRACT"
                    ), (r["sample"], r["status"], r["engine"])
                    for _ in range(10):
                        info = sf.describe_execution(executionArn=r["execution"])
                        if info["status"] != "RUNNING":
                            break
                        time.sleep(1)
                    assert info["status"] == "SUCCEEDED"
                    events = sf.get_execution_history(
                        executionArn=r["execution"], includeExecutionData=False
                    )["events"]
                    states = [
                        e["stateEnteredEventDetails"]["name"]
                        for e in events
                        if "stateEnteredEventDetails" in e
                    ]
                    assert "CheckCompletionRecipient" in states and not any(
                        "Notification" in n for n in states
                    )
                    assert sum("WaitForTextract" in n for n in states) == 1
                    r["workflow_s"] = round(
                        (info["stopDate"] - info["startDate"]).total_seconds(), 3
                    )
                    r["states"] = len(states)
                private.write_text(json.dumps(data))
                print(kind, len(data["rows"]), "verified", flush=True)
        assert len(set(r["execution"] for r in data["rows"])) == 20
        assert not any(counts()[1:])
    original = next(
        r["instances"][0]["attributes"]["definition"]
        for r in tf["resources"]
        if r["type"] == "aws_sfn_state_machine" and r["name"] == "pipeline"
    )
    assert sf.describe_state_machine(stateMachineArn=arn)["definition"] == original


if __name__ == "__main__":
    run()
