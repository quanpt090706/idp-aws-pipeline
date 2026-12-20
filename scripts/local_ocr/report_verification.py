"""Append A/B grades to the corpus CSV and report errors and review latency."""

import csv
import json
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from statistics import median

from lambdas.parse.parsers.common import normalize_label

from .pipeline import SOURCE_LABELS, sha256

COLUMNS = (
    "Lần test",
    "Tên tệp",
    "Loại",
    "Nguồn đọc",
    "Đúng/Tổng",
    "Độ chính xác",
    "Kết quả",
    "Lỗi hoặc thay đổi",
    "Thời gian (giây)",
)
COMPLETE = {"SUCCEEDED", "NEEDS_REVIEW"}
GRADE_FLAGS = {
    "GRADE_COLUMN",
    "GRADE_SCALE",
    "GRADE_COMPETING",
    "GRADE_LOW_CONFIDENCE",
    "GRADE_TABLE",
}
TOTAL_FLAGS = {
    "MISSING_TOTAL",
    "BALANCE_OR_PAID",
    "COMPETING_TOTALS",
    "MISALIGNED_TOTAL",
    "TOTAL_ARITHMETIC",
    "TOTAL_RECHECK",
    "TOTAL_MISMATCH",
    "LOW_CONFIDENCE",
    "MISSING_REQUIRED_FIELD",
}


def _read_report(path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    indexed = {(row["id"], row["iteration"]): row for row in rows}
    if not rows or len(indexed) != len(rows):
        raise ValueError(f"Expected unique document attempts in {path}")
    return indexed


def _label(value):
    return normalize_label(value or "")


def _value(value):
    return value.strip().upper().replace("−", "-") if isinstance(value, str) else value


def evaluate(row, reference):
    if not reference or row["status"] not in COMPLETE:
        return []
    if row["input_sha256"] != reference["sha256"]:
        raise ValueError(f"Reference SHA differs for {row['id']}")
    fields = row.get("extracted", {})
    available = list(enumerate(fields.get("subjects", [])))
    warnings = row.get("warnings", [])
    grade_page_flag = any(w.get("field") == "subjects" for w in warnings)
    output = []
    for target in reference["targets"]:
        if target["state"] != "verified":
            continue
        expected = _value(target["value"])
        if target["field"] == "total_amount":
            name = "Tổng tiền"
            actual = fields.get("total_amount")
            flagged = any(
                w.get("field") == "total_amount" and w.get("code") in TOTAL_FLAGS
                for w in warnings
            )
        else:
            label = target.get("name") or target.get("code")
            name = f"Điểm {label}"
            matched = next(
                (
                    i
                    for i, (_, item) in enumerate(available)
                    if (
                        target.get("code")
                        and _label(target["code"]) == _label(item.get("code"))
                    )
                    or (
                        target.get("name")
                        and _label(target["name"]) == _label(item.get("name"))
                    )
                ),
                None,
            )
            if matched is not None:
                index, subject = available.pop(matched)
                actual = (
                    subject.get("score")
                    if subject.get("score") is not None
                    else subject.get("letter_grade")
                )
                flagged = any(
                    w.get("field", "").startswith(f"subjects[{index}].")
                    and (
                        w.get("code") in GRADE_FLAGS
                        or w.get("field").endswith(".score")
                    )
                    for w in warnings
                )
            else:
                actual = None
                flagged = grade_page_flag
        output.append(
            {
                "name": name,
                "actual": _value(actual),
                "expected": expected,
                "correct": _value(actual) == expected,
                "flagged": flagged,
            }
        )
    return output


def _note(row, checks, previous):
    notes = []
    for index, check in enumerate(checks):
        if index < len(previous) and previous[index]["actual"] != check["actual"]:
            old = previous[index]
            decision = (
                "sửa đúng"
                if check["correct"]
                else "sửa sai"
                if old["correct"]
                else "vẫn sai"
            )
            notes.append(
                f"{check['name']}: {old['actual']} → {check['actual']}, {decision}"
            )
        elif not check["correct"]:
            notes.append(
                f"{check['name']}: {check['actual']} thay vì {check['expected']}"
            )
    if row.get("reject_reason") or row.get("error_code"):
        notes.append(row.get("reject_reason") or row.get("error_code"))
    records = row.get("verification", {}).get("records", [])
    for record in records[:5]:
        text = f"Trang {record['page']}, {record.get('subject') or record['field']}: {record['reason']}"
        if record["reread"] is not None:
            text += f" Đọc lại: {record['reread']}."
        notes.append(text)
    if len(records) > 5:
        notes.append(f"Còn {len(records) - 5} vùng trong bằng chứng JSON.")
    return " | ".join(notes)


def _summarize(entries):
    counts = Counter()
    latency = {True: [], False: []}
    for row, checks in entries:
        counts["documents"] += 1
        counts[f"status_{row['status']}"] += 1
        if row["status"] in COMPLETE:
            attempts = any(
                record.get("attempted")
                for record in row.get("verification", {}).get("records", [])
            )
            latency[attempts].append(row["ocr_timing"]["elapsed_ms"] / 1000)
        if not checks:
            continue
        counts["scored_documents"] += 1
        counts["targets"] += len(checks)
        counts["correct"] += sum(c["correct"] for c in checks)
        counts["errors_without_field_warning"] += sum(
            not c["correct"] and not c["flagged"] for c in checks
        )
        counts["errors_in_succeeded"] += sum(
            not c["correct"] and row["status"] == "SUCCEEDED" for c in checks
        )
        counts["correct_documents_sent_to_review"] += (
            all(c["correct"] for c in checks) and row["status"] == "NEEDS_REVIEW"
        )
        counts["correct_documents_with_target_warning"] += all(
            c["correct"] for c in checks
        ) and any(c["flagged"] for c in checks)
    return {
        **counts,
        "timings": {
            ("reread" if attempts else "no_reread"): {
                "count": len(times),
                "median_s": median(times) if times else None,
            }
            for attempts, times in latency.items()
        },
    }


def compare_runs(before, after, reference_path, csv_path, summary_path, labels):
    refs = json.loads(reference_path.read_text(encoding="utf-8"))["samples"]
    a, b = _read_report(before), _read_report(after)
    if a.keys() != b.keys():
        raise ValueError(
            "A and B must have identical document IDs and iteration counts"
        )
    output = []
    report = {
        "reference_sha256": sha256(reference_path.read_bytes()),
        "scoring_code_sha256": sha256(Path(__file__).read_bytes()),
        "splits": {},
        "document_types": {},
    }
    a_rows, b_rows = {}, {}
    for key, old in a.items():
        new = b[key]
        if any(
            old[field] != new[field]
            for field in ("input_sha256", "split", "group", "path")
        ):
            raise ValueError(f"A/B mismatch for {key}")
        ref = refs.get(old["id"])
        a_rows[key] = evaluate(old, ref)
        b_rows[key] = evaluate(new, ref)
    for label, rows, checks_by_id in zip(labels, (a, b), (a_rows, b_rows), strict=True):
        for key, row in rows.items():
            checks = checks_by_id[key]
            correct = sum(c["correct"] for c in checks)
            filename = Path(row["path"]).name
            # Prevent Excel from treating data-derived cells as formulas.
            filename = (
                filename
                if not filename.startswith(("=", "+", "-", "@"))
                else "'" + filename
            )
            output.append(
                (
                    label,
                    filename,
                    "Hóa đơn" if row["document_type"] == "INVOICE" else "Bảng điểm",
                    row.get("ocr_source")
                    or SOURCE_LABELS.get(row.get("measurement"), ""),
                    f"{correct}/{len(checks)}" if checks else "",
                    f"{correct / len(checks):.2%}" if checks else "",
                    row["status"],
                    _note(row, checks, a_rows[key] if rows is b else []),
                    f"{row['ocr_timing']['elapsed_ms'] / 1000:.3f}",
                )
            )
    for split in ("all", "development", "holdout"):
        keys = [
            key for key, row in a.items() if split == "all" or row["split"] == split
        ]
        deltas = Counter(
            corrected_fields=0, regressed_fields=0, changed_wrong_to_wrong=0
        )
        for key in keys:
            for left, right in zip(a_rows[key], b_rows[key]):
                deltas["corrected_fields"] += not left["correct"] and right["correct"]
                deltas["regressed_fields"] += left["correct"] and not right["correct"]
                deltas["changed_wrong_to_wrong"] += (
                    not left["correct"]
                    and not right["correct"]
                    and left["actual"] != right["actual"]
                )
        report["splits"][split] = {
            labels[0]: _summarize([(a[k], a_rows[k]) for k in keys]),
            labels[1]: _summarize([(b[k], b_rows[k]) for k in keys]),
            "changes": dict(deltas),
        }
    for kind in ("INVOICE", "TRANSCRIPT"):
        keys = [key for key, row in a.items() if row["document_type"] == kind]
        report["document_types"][kind] = {
            labels[0]: _summarize([(a[k], a_rows[k]) for k in keys]),
            labels[1]: _summarize([(b[k], b_rows[k]) for k in keys]),
        }
    header_needed = not csv_path.exists() or csv_path.stat().st_size == 0
    if not header_needed:
        with csv_path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream)
            if tuple(next(reader)) != COLUMNS:
                raise ValueError("Existing CSV headers differ")
            if any(row[0] in labels for row in reader if row):
                raise ValueError("Run label already exists in CSV")
    with csv_path.open(
        "a", encoding="utf-8-sig" if header_needed else "utf-8", newline=""
    ) as stream:
        writer = csv.writer(stream)
        if header_needed:
            writer.writerow(COLUMNS)
        writer.writerows(output)
    summary_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main():
    parser = ArgumentParser(description=__doc__)
    for arg in ("before", "after", "reference", "csv", "summary"):
        parser.add_argument(f"--{arg}", type=Path, required=True)
    parser.add_argument("--labels", nargs=2, default=("A", "B"))
    args = parser.parse_args()
    if len(set(args.labels)) != 2 or any(
        not x or x.startswith(("=", "+", "-", "@")) for x in args.labels
    ):
        parser.error("Use two distinct, plain text run labels")
    compare_runs(
        args.before, args.after, args.reference, args.csv, args.summary, args.labels
    )


if __name__ == "__main__":
    main()
