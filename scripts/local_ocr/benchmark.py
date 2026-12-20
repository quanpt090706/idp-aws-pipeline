"""Run the same uploaded bytes as the web app and save per-document evidence."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
import math
import os
from pathlib import Path
import platform
from statistics import median
import sys
import unicodedata

from lambdas.validate.rules import content_type_for
from .pipeline import CACHE, process_document, sha256, versions

ROOT = Path("tests/samples/web_corpus")
ROWS = {"items": "description", "courses": "name"}
ERRORS = {"wrong", "missing", "extra"}


def normalize(value):
    if isinstance(value, str):
        return unicodedata.normalize("NFC", " ".join(value.split())).casefold() or None
    if isinstance(value, list):
        return [normalize(v) for v in value] or None
    return value


def check_field(field, expected, actual):
    left, right = normalize(expected), normalize(actual)
    if left is None:
        verdict = "absent" if right is None else "extra"
    elif right is None:
        verdict = "missing"
    else:
        verdict = "correct" if left == right else "wrong"
    return dict(field=field, expected=expected, actual=actual, verdict=verdict)


def check_rows(field, reference, actual, key):
    remaining = list(actual or [])
    checks = []
    for index, row in enumerate(reference or []):
        expected_code, expected_name = normalize(row.get("code")), normalize(row.get(key))
        matches = []
        for actual_index, other in enumerate(remaining):
            same_code = expected_code and expected_code == normalize(other.get("code"))
            same_name = expected_name and expected_name == normalize(other.get(key))
            if same_code or same_name:
                matches.append((2 * bool(same_code) + bool(same_name), actual_index))
        best = max(matches, key=lambda item: item[0], default=None)
        match = remaining.pop(best[1]) if best else {}
        checks.extend(check_field(f"{field}[{index}].{name}", value, match.get(name))
                      for name, value in row.items())
    checks.extend(check_field(f"{field}.extra[{index}]", None, row)
                  for index, row in enumerate(remaining))
    if not checks:
        checks.append(check_field(field, None, None))
    return checks


def score(reference, extracted):
    checks = []
    for field, expected in reference.items():
        actual = extracted.get("subjects" if field == "courses" else field)
        if field in ROWS:
            checks.extend(check_rows(field, expected, actual, ROWS[field]))
        else:
            checks.append(check_field(field, expected, actual))
    return checks


def metrics(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[(row["group"], row["split"], row.get("measurement", "UNMEASURED"))].append(row)
    summary = []
    for (group, split, measurement), group_rows in sorted(groups.items()):
        phases = defaultdict(list)
        counts = Counter()
        blind_successes = set()
        scored = set()
        complete = set()
        for row in group_rows:
            if row.get("measurement") in ("PDF_TEXT", "NEW_LOCAL_OCR", "TEXTRACT_REPLAY") and row["status"] in (
                "SUCCEEDED", "NEEDS_REVIEW"
            ):
                for name, value in row["ocr_timing"].items():
                    if name.endswith("_ms"):
                        phases[name].append(value)
                        if name == "elapsed_ms" and row["ocr_timing"]["ocr_pages"]:
                            state = "warm" if row["ocr_timing"]["model_cache_hit"] else "cold_model"
                            phases[f"{state}_elapsed_ms"].append(value)
            if row["checks"]:
                counts.update(check["verdict"] for check in row["checks"])
                scored.add(row["id"])
                if row["reference_state"] == "read" and row["eligibility"] == "readable":
                    complete.add(row["id"])
            if row["status"] == "SUCCEEDED" and any(check["verdict"] in ERRORS for check in row["checks"]):
                blind_successes.add(row["id"])
        phases = {
            name: {"n": len(values), "median_ms": round(median(values), 3),
                   "p95_ms": sorted(values)[math.ceil(len(values) * 0.95) - 1]}
            for name, values in sorted(phases.items())
        }
        denominator = counts["correct"] + counts["wrong"] + counts["missing"]
        summary.append(dict(group=group, split=split, measurement=measurement,
                            samples=len({r["id"] for r in group_rows}), attempts=len(group_rows),
                            scored_samples=len(scored), complete_references=len(complete),
                            correct_rate=counts["correct"] / denominator if denominator else None,
                            verdicts=dict(counts), succeeded_with_errors=sorted(blind_successes), timings=phases))
    return summary


def run(manifest, output, repeats, ids, verification="warn", *, fresh=False):
    samples = json.loads(manifest.read_text(encoding="utf-8"))["samples"]
    if ids:
        samples = [sample for sample in samples if sample["id"] in ids]
    identifiers = {sample["id"] for sample in samples}
    if not samples or len(identifiers) != len(samples) or (ids and identifiers != set(ids)):
        raise ValueError("Expected distinct, known sample IDs")
    output.mkdir(parents=True, exist_ok=False)
    evidence = output / "raw"
    evidence.mkdir()
    version = versions()
    version.update(python=sys.version, platform=platform.platform(), available_cpus=os.cpu_count())
    rows = []
    with (output / "documents.jsonl").open("w", encoding="utf-8") as report:
        for iteration in range(1, repeats + 1):
            for sample in samples:
                path = manifest.parent / sample["path"]
                content = path.read_bytes()
                if sha256(content) != sample["sha256"]:
                    raise ValueError(f"{path} differs from the reviewed input")
                result, raw = process_document(
                    content, path.name, sample["document_type"], content_type_for(path.name),
                    sample.get("requested_language", "AUTO"), sample.get("requested_date_order", "AUTO"),
                    verification=verification!="off", apply_corrections=verification=="apply",
                    cache=None if fresh else CACHE,
                )
                row = {**sample, **result, "iteration": iteration, "version": version,
                       "verification_mode": verification, "fresh_read": fresh}
                row["process_first_document"] = not rows
                if raw is not None:
                    raw_path = evidence / f"{sample['id']}-{iteration}.json"
                    raw_path.write_text(json.dumps(raw, ensure_ascii=False, default=str), encoding="utf-8")
                    row["raw"] = str(raw_path.relative_to(output))
                row["checks"] = (
                    score(row["reference"], result.get("extracted", {}))
                    if result["status"] in ("SUCCEEDED", "NEEDS_REVIEW") else []
                )
                rows.append(row)
                print(json.dumps(row, ensure_ascii=False, default=str), file=report, flush=True)
    summary = {"version": version, "measurements": metrics(rows),
           "succeeded_with_errors": sorted({row["id"] for row in rows if row["status"] == "SUCCEEDED"
                                          and any(check["verdict"] in ERRORS for check in row["checks"])}),
           "statuses": dict(Counter(row["status"] for row in rows))}
    (output / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                         encoding="utf-8")


def compare(before, after):
    def index(report):
        return {(row["id"], row["iteration"], row["input_sha256"]): row
                for row in (json.loads(line) for line in report.read_text(encoding="utf-8").splitlines())}

    baseline, candidate = index(before), index(after)
    if baseline.keys() != candidate.keys():
        raise ValueError("Comparison needs identical inputs and repetition counts")
    deltas = []
    for identity, previous in baseline.items():
        current = candidate[identity]
        for field in ("reference", "reference_state", "split"):
            if previous[field] != current[field]:
                raise ValueError(f"Comparison references changed for {identity[0]}")
        previous_checks = {check["field"]: check["verdict"] for check in previous["checks"]}
        current_checks = {check["field"]: check["verdict"] for check in current["checks"]}
        deltas.append({
            "id": identity[0], "iteration": identity[1], "sha256": identity[2],
            "before_route": previous.get("measurement"), "after_route": current.get("measurement"),
            "before_status": previous["status"], "after_status": current["status"],
            "lost_correct_fields": sorted(name for name, verdict in previous_checks.items()
                                          if verdict == "correct" and current_checks.get(name) != "correct"),
            "gained_correct_fields": sorted(name for name, verdict in current_checks.items()
                                            if verdict == "correct" and previous_checks.get(name) != "correct"),
            "before_ms": previous["ocr_timing"]["elapsed_ms"], "after_ms": current["ocr_timing"]["elapsed_ms"],
        })
    return {"before": metrics(baseline.values()), "after": metrics(candidate.values()), "documents": deltas}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "manifest.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--id", action="append")
    parser.add_argument("--verification", choices=("off", "warn", "apply"), default="warn")
    parser.add_argument("--fresh", action="store_true", help="Read input locally without Textract cache")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("BEFORE_JSONL", "AFTER_JSONL"))
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    if args.compare:
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(compare(*args.compare), output, indent=2, ensure_ascii=False)
    else:
        run(args.manifest, args.output, args.repeats, args.id, args.verification, fresh=args.fresh)


if __name__ == "__main__":
    main()
