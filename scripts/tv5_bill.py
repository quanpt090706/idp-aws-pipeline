"""One paid Cost Explorer call. Explicit confirmation required. December 2026 snapshot."""

from botocore.config import Config
from tv5_measure import base, check, json, s, sys

if sys.argv[1:] != ["--one-paid-query"] or (base / "bill.json").exists():
    sys.exit("Existing snapshot or missing --one-paid-query")
check()
ce = s.client(
    "ce", region_name="us-east-1", config=Config(retries={"total_max_attempts": 1})
)
x = ce.get_cost_and_usage(
    TimePeriod={"Start": "2026-12-01", "End": "2026-12-21"},
    Granularity="MONTHLY",
    Metrics=["UnblendedCost"],
    GroupBy=[{"Type": "DIMENSION", "Key": k} for k in ("SERVICE", "RECORD_TYPE")],
)
assert not x.get("NextPageToken")
v = x["ResultsByTime"][0]
(base / "bill.json").write_text(json.dumps(v))
print("Estimated", v["Estimated"], len(v["Groups"]))
