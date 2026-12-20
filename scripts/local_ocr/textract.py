"""Plan and explicitly authorize async Textract captures in AWS dev."""

from argparse import ArgumentParser
from decimal import Decimal
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic, sleep

import boto3
import pymupdf

from lambdas.parse.handler import MAX_DOCUMENT_RESULTS, MAX_EXPENSE_RESULTS, _merge_result_page
from lambdas.validate.rules import content_type_for
from .pipeline import CACHE, cache_path, read_capture, sha256

REGION = "ap-southeast-1"
RATES = {"INVOICE": Decimal("0.010"), "TRANSCRIPT": Decimal("0.065")}
PRICE_SOURCE = "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonTextract/current/ap-southeast-1/index.json"


def page_count(path, content):
    if content_type_for(path.name) != "application/pdf":
        return 1
    with pymupdf.open(stream=content, filetype="pdf") as document:
        return document.page_count


def corpus_file(corpus, relative):
    root = corpus.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or content_type_for(path.name) is None:
        raise ValueError(f"Unsupported corpus path: {relative}")
    return path


def write_new(path, data):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(data, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.close()
            os.link(temporary, path)
        finally:
            temporary.unlink()


def make_plan(report, corpus, output, ids):
    rows = [json.loads(line) for line in report.read_text(encoding="utf-8").splitlines()]
    files = {}
    for row in rows:
        if row.get("error_code") != "TEXTRACT_CACHE_MISS" or (ids and row["id"] not in ids):
            continue
        kind, digest = row["document_type"], row["input_sha256"]
        if read_capture(CACHE, digest, kind) is not None:
            continue
        path = corpus_file(corpus, row["path"])
        content = path.read_bytes()
        if sha256(content) != digest:
            raise ValueError(f"Input changed for {path}")
        pages = page_count(path, content)
        files[digest, kind] = {"id": row["id"], "path": row["path"], "document_type": kind,
                               "sha256": digest, "pages": pages}
    if ids and set(ids) != {item["id"] for item in files.values()}:
        raise ValueError("Selected IDs must be uncached Textract inputs")
    plan = {"region": REGION, "price_source": PRICE_SOURCE, "files": list(files.values())}
    plan.update(totals(plan["files"]))
    write_new(output, plan)
    print(json.dumps({"plan_sha256": sha256(output.read_bytes()), "pages": plan["pages"],
                      "estimated_usd": plan["estimated_usd"]}))


def totals(files):
    pages = sum(item["pages"] for item in files)
    cost = sum((item["pages"] * RATES[item["document_type"]] for item in files), Decimal(0))
    return {"pages": pages, "estimated_usd": str(cost)}


def capture_job(textract, bucket, key, token, kind):
    invoice = kind == "INVOICE"
    start_job = textract.start_expense_analysis if invoice else textract.start_document_analysis
    get_job = textract.get_expense_analysis if invoice else textract.get_document_analysis
    params = {} if invoice else {"FeatureTypes": ["TABLES", "FORMS"]}
    started = monotonic()
    job_id = start_job(DocumentLocation={"S3Object": {"Bucket": bucket, "Name": key}},
                       ClientRequestToken=token, **params)["JobId"]
    deadline = monotonic() + 900
    args = {"JobId": job_id, "MaxResults": MAX_EXPENSE_RESULTS if invoice else MAX_DOCUMENT_RESULTS}
    while True:
        page = get_job(**args)
        status = page["JobStatus"]
        if status != "IN_PROGRESS":
            break
        if monotonic() >= deadline:
            raise TimeoutError(f"Textract job {job_id} is still running")
        sleep(3)
    if status not in ("SUCCEEDED", "PARTIAL_SUCCESS"):
        raise RuntimeError(f"Textract job {job_id}: {status}")
    ready_ms = (monotonic() - started) * 1000
    raw = {}
    _merge_result_page(raw, page)
    while page.get("NextToken"):
        page = get_job(**args, NextToken=page["NextToken"])
        _merge_result_page(raw, page)
    return {"job_id": job_id, "job_status": status, "raw": raw, "region": REGION,
            "aws_textract_ready_ms": round(ready_ms, 1),
            "aws_textract_fetch_total_ms": round((monotonic() - started) * 1000, 1)}


def fetch(args):
    data = args.plan.read_bytes()
    if sha256(data) != args.approve_sha256:
        raise ValueError("Plan SHA-256 differs from the approved SHA-256")
    plan = json.loads(data)
    files = plan["files"]
    quote = totals(files)
    if plan["region"] != REGION or quote["pages"] > args.max_pages or Decimal(quote["estimated_usd"]) > args.max_usd:
        raise ValueError("Plan exceeds the approved region, page count or cost")
    if (not files or any(type(row["pages"]) is not int or row["pages"] < 1 for row in files)
            or len({(row["sha256"], row["document_type"]) for row in files}) != len(files)):
        raise ValueError("The plan must contain unique document inputs")

    # Verify every input before the first paid request. Read again before the
    # individual upload so file changes during the run are detected as well.
    for row in files:
        path = corpus_file(args.corpus, row["path"])
        content = path.read_bytes()
        if sha256(content) != row["sha256"] or page_count(path, content) != row["pages"]:
            raise ValueError(f"Input changed for {path}")

    session = boto3.Session(profile_name=args.profile, region_name=REGION)
    if session.client("sts").get_caller_identity()["Account"] != args.expected_account:
        raise ValueError("AWS account differs from the approved dev account")
    s3 = session.client("s3")
    bucket = args.dev_bucket
    if s3.get_bucket_location(Bucket=bucket, ExpectedBucketOwner=args.expected_account)["LocationConstraint"] != REGION:
        raise ValueError("Bucket is outside the approved region")
    tags = s3.get_bucket_tagging(Bucket=bucket, ExpectedBucketOwner=args.expected_account)["TagSet"]
    if {tag["Key"].casefold(): tag["Value"].casefold() for tag in tags}.get("environment") != "dev":
        raise ValueError("S3 bucket must have environment=dev")

    textract = session.client("textract")
    CACHE.mkdir(parents=True, exist_ok=True)
    for row in files:
        kind, digest = row["document_type"], row["sha256"]
        if read_capture(CACHE, digest, kind) is not None:
            continue
        path = corpus_file(args.corpus, row["path"])
        content = path.read_bytes()
        if sha256(content) != digest or page_count(path, content) != row["pages"]:
            raise ValueError(f"Input changed for {path}")
        key = f"local-ocr-capture/{digest}{path.suffix.lower()}"
        s3.put_object(Bucket=bucket, Key=key, Body=content, ContentType=content_type_for(path.name),
                      ExpectedBucketOwner=args.expected_account)
        token = sha256(f"{args.approve_sha256}:{bucket}:{key}:{kind}".encode())
        capture = capture_job(textract, bucket, key, token, kind)
        capture.update(sha256=digest, document_type=kind, pages=row["pages"],
                       capture_method="AWS_DEV_ASYNC")
        path = cache_path(CACHE, digest, kind)
        write_new(path, capture)
        print(f"{row['id']} {capture['job_status']} {path}", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan")
    plan.add_argument("--report", type=Path, required=True)
    plan.add_argument("--corpus", type=Path, required=True)
    plan.add_argument("--output", type=Path, required=True)
    plan.add_argument("--id", action="append")
    execute = commands.add_parser("fetch")
    execute.add_argument("--plan", type=Path, required=True)
    execute.add_argument("--corpus", type=Path, required=True)
    execute.add_argument("--approve-sha256", required=True)
    execute.add_argument("--max-pages", type=int, required=True)
    execute.add_argument("--max-usd", type=Decimal, required=True)
    execute.add_argument("--expected-account", required=True)
    execute.add_argument("--dev-bucket", required=True)
    execute.add_argument("--profile", required=True)
    args = parser.parse_args()
    if args.command == "plan":
        make_plan(args.report, args.corpus, args.output, args.id)
    else:
        fetch(args)


if __name__ == "__main__":
    main()
