from __future__ import annotations

import json
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from lambdas.parse import handler


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def load_json(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def load_invoice_textract():
    raw = load_json(FIXTURES / "textract" / "invoice.json")
    raw["ExpenseDocuments"][0]["Blocks"] = [{"BlockType": "LINE", "Text": "Hóa đơn"}]
    return raw


def dynamodb_item(**overrides):
    values = {
        "job_id": "job-001",
        "task_token": "secret-task-token",
        "document_id": "doc-001",
        "user_id": "user-001",
        "document_type": "INVOICE",
    }
    values.update(overrides)
    return {name: {"S": value} for name, value in values.items()}


class FakeDynamoDB:
    def __init__(self, item):
        self.item = item
        self.update_calls = []

    def get_item(self, **arguments):
        return {"Item": self.item}

    def update_item(self, **arguments):
        self.update_calls.append(arguments)
        return {}


class FakeTextract:
    def __init__(self, pages):
        self.pages = list(pages)
        self.expense_calls = []
        self.document_calls = []

    def get_expense_analysis(self, **arguments):
        self.expense_calls.append(arguments)
        return self.pages.pop(0)

    def get_document_analysis(self, **arguments):
        self.document_calls.append(arguments)
        return self.pages.pop(0)


class FakeS3:
    def __init__(self):
        self.put_calls = []

    def put_object(self, **arguments):
        self.put_calls.append(arguments)
        return {}


class FakeStepFunctions:
    def __init__(self):
        self.success_calls = []
        self.failure_calls = []

    def send_task_success(self, **arguments):
        self.success_calls.append(arguments)
        return {}

    def send_task_failure(self, **arguments):
        self.failure_calls.append(arguments)
        return {}


def sns_event(status="SUCCEEDED", api="StartExpenseAnalysis"):
    message = {
        "JobId": "job-001",
        "Status": status,
        "API": api,
    }
    return {"Records": [{"Sns": {"Message": json.dumps(message)}}]}


@pytest.fixture(autouse=True)
def configured_environment(monkeypatch):
    monkeypatch.setenv("DOCUMENTS_TABLE", "documents")
    monkeypatch.setenv("JOB_CALLBACKS_TABLE", "job-callbacks")
    monkeypatch.setenv("S3_RESULTS_BUCKET", "results-bucket")
    monkeypatch.setenv("CONFIDENCE_THRESHOLD", "80")


def install_clients(monkeypatch, *, item, pages):
    clients = {
        "dynamodb": FakeDynamoDB(item),
        "textract": FakeTextract(pages),
        "s3": FakeS3(),
        "stepfunctions": FakeStepFunctions(),
    }
    monkeypatch.setattr(handler, "_client", clients.__getitem__)
    return clients


def test_successful_invoice_callback_stores_raw_and_resumes_workflow(monkeypatch):
    raw = load_invoice_textract()
    expected = load_json(FIXTURES / "expected" / "invoice.json")
    clients = install_clients(
        monkeypatch, item=dynamodb_item(), pages=[raw]
    )

    result = handler.lambda_handler(sns_event(), None)

    assert result["processed"] == 1
    assert result["results"][0]["status"] == "SUCCEEDED"
    assert len(clients["s3"].put_calls) == 1
    stored = clients["s3"].put_calls[0]
    assert stored["Bucket"] == "results-bucket"
    assert stored["Key"].startswith("user_id=user-001/year=")
    assert stored["Key"].endswith("/doc-001.json")
    assert json.loads(stored["Body"].decode("utf-8")) == raw

    callback = clients["stepfunctions"].success_calls[0]
    callback_output = json.loads(callback["output"])
    assert callback["taskToken"] == "secret-task-token"
    assert callback_output["status"] == "SUCCEEDED"
    assert callback_output["confidence"] == expected["confidence"]
    assert callback_output["extracted"] == expected["extracted"]
    assert clients["textract"].expense_calls[0]["MaxResults"] == 20
    assert clients["dynamodb"].update_calls


def test_bookkeeping_failure_after_success_does_not_send_failure(monkeypatch, caplog):
    raw = load_invoice_textract()
    clients = install_clients(monkeypatch, item=dynamodb_item(), pages=[raw])

    def fail_bookkeeping(*args):
        raise RuntimeError("Callback bookkeeping is unavailable")

    monkeypatch.setattr(handler, "_mark_completed", fail_bookkeeping)
    result = handler.lambda_handler(sns_event(), None)

    assert result["results"][0]["status"] == "SUCCEEDED"
    assert len(clients["stepfunctions"].success_calls) == 1
    assert clients["stepfunctions"].failure_calls == []
    assert "Callback bookkeeping is unavailable" in caplog.text


def test_low_confidence_result_is_marked_for_review(monkeypatch):
    raw = load_invoice_textract()
    vendor = next(
        field
        for field in raw["ExpenseDocuments"][0]["SummaryFields"]
        if field["Type"]["Text"] == "VENDOR_NAME"
    )
    vendor["ValueDetection"]["Confidence"] = 40.0
    clients = install_clients(
        monkeypatch, item=dynamodb_item(), pages=[raw]
    )

    result = handler.lambda_handler(sns_event(), None)

    assert result["results"][0]["status"] == "NEEDS_REVIEW"
    output = json.loads(clients["stepfunctions"].success_calls[0]["output"])
    assert output["status"] == "NEEDS_REVIEW"
    assert any(warning["code"] == "LOW_CONFIDENCE" for warning in output["warnings"])


def test_ambiguous_invoice_date_is_marked_for_review(monkeypatch):
    raw = load_invoice_textract()
    date_field = next(
        field
        for field in raw["ExpenseDocuments"][0]["SummaryFields"]
        if field["Type"]["Text"] == "INVOICE_RECEIPT_DATE"
    )
    date_field["ValueDetection"]["Text"] = "03/04/2025"
    clients = install_clients(monkeypatch, item=dynamodb_item(), pages=[raw])

    result = handler.lambda_handler(sns_event(), None)

    assert result["results"][0]["status"] == "NEEDS_REVIEW"
    output = json.loads(clients["stepfunctions"].success_calls[0]["output"])
    assert output["status"] == "NEEDS_REVIEW"
    assert output["extracted"]["invoice_date"] is None
    warning, = output["warnings"]
    assert warning["code"] == "AMBIGUOUS_DATE"
    assert warning["field"] == "invoice_date"
    assert warning["raw_value"] == "03/04/2025"
    assert warning["candidates"] == ["2025-03-04", "2025-04-03"]


def test_transcript_callback_uses_document_analysis(monkeypatch):
    raw = load_json(FIXTURES / "textract" / "transcript.json")
    clients = install_clients(
        monkeypatch,
        item=dynamodb_item(document_type="TRANSCRIPT"),
        pages=[raw],
    )

    result = handler.lambda_handler(
        sns_event(api="StartDocumentAnalysis"), None
    )

    assert result["results"][0]["status"] == "SUCCEEDED"
    assert len(clients["textract"].document_calls) == 1
    assert not clients["textract"].expense_calls


def test_all_textract_pages_are_collected(monkeypatch):
    pages = [
        {"Blocks": [{"Id": "one"}], "NextToken": "page-2"},
        {"Blocks": [{"Id": "two"}]},
    ]
    clients = install_clients(
        monkeypatch,
        item=dynamodb_item(document_type="TRANSCRIPT"),
        pages=pages,
    )

    combined = handler._get_all_results("job-001", "TRANSCRIPT")

    assert combined["Blocks"] == [{"Id": "one"}, {"Id": "two"}]
    assert clients["textract"].document_calls[0]["MaxResults"] == 1_000
    assert clients["textract"].document_calls[1]["NextToken"] == "page-2"


def test_failed_textract_job_resumes_failure_branch(monkeypatch):
    clients = install_clients(
        monkeypatch, item=dynamodb_item(), pages=[]
    )

    result = handler.lambda_handler(sns_event(status="FAILED"), None)

    assert result["results"][0]["status"] == "FAILED"
    assert not clients["stepfunctions"].success_calls
    failure = clients["stepfunctions"].failure_calls[0]
    assert failure["taskToken"] == "secret-task-token"
    assert failure["error"] == "TextractExecutionError"


@pytest.mark.parametrize("status", ["SUCCEEDED", "FAILED"])
def test_retry_rotates_token_during_callback(monkeypatch, status):
    clients = install_clients(monkeypatch, item=dynamodb_item(), pages=[load_invoice_textract()])
    calls = []

    def rotate(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            clients["dynamodb"].item = dynamodb_item(task_token="replacement")
            raise ClientError({"Error": {"Code": "TaskTimedOut"}}, "SendTask")

    method = "send_task_success" if status == "SUCCEEDED" else "send_task_failure"
    monkeypatch.setattr(clients["stepfunctions"], method, rotate)
    handler.lambda_handler(sns_event(status=status), None)
    assert calls == [calls[0], {**calls[0], "taskToken": "replacement"}]
    assert calls[0]["taskToken"] == "secret-task-token"
    update = clients["dynamodb"].update_calls[-1]
    assert update["ConditionExpression"] == "task_token = :token"
    assert update["ExpressionAttributeValues"][":token"] == {"S": "replacement"}
    assert clients["stepfunctions"].failure_calls == []


def test_callback_does_not_redirect_to_another_document(monkeypatch):
    clients = install_clients(monkeypatch, item=dynamodb_item(), pages=[load_invoice_textract()])

    def rotate(**kwargs):
        clients["dynamodb"].item = dynamodb_item(task_token="other", document_id="other")
        raise ClientError({"Error": {"Code": "InvalidToken"}}, "SendTaskSuccess")

    monkeypatch.setattr(clients["stepfunctions"], "send_task_success", rotate)
    with pytest.raises(ClientError, match="InvalidToken"):
        handler.lambda_handler(sns_event(), None)
    assert clients["stepfunctions"].failure_calls == []


def test_duplicate_completed_callback_is_ignored(monkeypatch):
    clients = install_clients(
        monkeypatch,
        item=dynamodb_item(callback_status="COMPLETED"),
        pages=[],
    )

    result = handler.lambda_handler(sns_event(), None)

    assert result["results"][0]["status"] == "ALREADY_COMPLETED"
    assert not clients["stepfunctions"].success_calls
    assert not clients["stepfunctions"].failure_calls


def test_partial_textract_result_requires_review(monkeypatch):
    raw = load_invoice_textract()
    clients = install_clients(
        monkeypatch, item=dynamodb_item(), pages=[raw]
    )

    result = handler.lambda_handler(
        sns_event(status="PARTIAL_SUCCESS"), None
    )

    assert result["results"][0]["status"] == "NEEDS_REVIEW"
    output = json.loads(clients["stepfunctions"].success_calls[0]["output"])
    assert any(
        warning["code"] == "TEXTRACT_PARTIAL_SUCCESS"
        for warning in output["warnings"]
    )


def test_invalid_sns_message_is_rejected():
    event = {"Records": [{"Sns": {"Message": "not-json"}}]}

    with pytest.raises(ValueError, match="not valid JSON"):
        handler.lambda_handler(event, None)


def test_upload_hints_cross_checked_against_textract(monkeypatch):
    import boto3
    from moto import mock_aws

    raw = load_invoice_textract()
    fields = raw["ExpenseDocuments"][0]["SummaryFields"]
    date_field = next(f for f in fields if f["Type"]["Text"] == "INVOICE_RECEIPT_DATE")
    date_field["ValueDetection"]["Text"] = "25/04/2025"
    clients = install_clients(monkeypatch, item=dynamodb_item(), pages=[raw])
    with mock_aws():
        table = boto3.resource("dynamodb", region_name="us-east-1").create_table(
            TableName="documents",
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        key = {"PK": "USER#user-001", "SK": "DOC#doc-001"}
        table.put_item(Item={
            **key, "document_type": "INVOICE", "status": "PROCESSING",
            "requested_language": "en", "requested_date_order": "MDY",
        })
        ddb = boto3.client("dynamodb", region_name="us-east-1")
        update_callback = clients["dynamodb"].update_item

        def update_item(**kwargs):
            if kwargs["TableName"] == "documents":
                return ddb.update_item(**kwargs)
            return update_callback(**kwargs)

        monkeypatch.setattr(clients["dynamodb"], "update_item", update_item)
        handler.lambda_handler(sns_event(), None)
        row = table.get_item(Key=key)["Item"]
        assert (row["requested_language"], row["requested_date_order"]) == ("en", "MDY")
        assert row["detected_language"] == row["effective_language"] == "vi"
        assert row["detected_document_type"] == "INVOICE"
        assert row["ocr_engine"] == "TEXTRACT"

    output = json.loads(clients["stepfunctions"].success_calls[0]["output"])
    assert output["status"] == "NEEDS_REVIEW"
    assert output["extracted"]["invoice_date"] is None
    warnings = {warning["code"]: warning for warning in output["warnings"]}
    assert set(warnings) == {"LANGUAGE_MISMATCH", "DATE_ORDER_MISMATCH"}
    assert warnings["DATE_ORDER_MISMATCH"]["candidates"] == ["2025-04-25"]
    assert warnings["DATE_ORDER_MISMATCH"]["raw_value"] == "25/04/2025"


@pytest.mark.parametrize("change,field,code", [
    ("total", "total_amount", "TOTAL_MISMATCH"),
    ("quantity", "items[0].amount", "LINE_ITEM_MISMATCH"),
    ("item_score", "items[0].quantity", "LOW_CONFIDENCE"),
    ("tax_score", "tax_amount", "LOW_CONFIDENCE"),
])
def test_high_average_cannot_hide_invoice_errors(monkeypatch, change, field, code):
    raw = load_invoice_textract()
    expense = raw["ExpenseDocuments"][0]
    summary = {f["Type"]["Text"]: f["ValueDetection"] for f in expense["SummaryFields"]}
    row = expense["LineItemGroups"][0]["LineItems"][0]["LineItemExpenseFields"]
    quantity = next(f["ValueDetection"] for f in row if f["Type"]["Text"] == "QUANTITY")
    if change == "total":
        summary["TOTAL"]["Text"] = "451.000 VND"
    elif change == "quantity":
        quantity["Text"] = "3"
    elif change == "item_score":
        quantity["Confidence"] = 60
    else:
        summary["TAX"]["Confidence"] = 70
    clients = install_clients(monkeypatch, item=dynamodb_item(), pages=[raw])
    handler.lambda_handler(sns_event(), None)
    output = json.loads(clients["stepfunctions"].success_calls[0]["output"])
    assert output["status"] == "NEEDS_REVIEW" and output["confidence"] > 90
    assert (code, field) in [(w["code"], w["field"]) for w in output["warnings"]]


def test_resolved_date_is_informational(monkeypatch):
    raw = load_invoice_textract()
    expense = raw["ExpenseDocuments"][0]
    expense["Blocks"].append({"BlockType": "LINE", "Text": "Hạn thanh toán 25/04/2025"})
    field = next(f for f in expense["SummaryFields"] if f["Type"]["Text"] == "INVOICE_RECEIPT_DATE")
    field["ValueDetection"]["Text"] = "03/04/2025"
    clients = install_clients(monkeypatch, item=dynamodb_item(), pages=[raw])
    handler.lambda_handler(sns_event(), None)
    output = json.loads(clients["stepfunctions"].success_calls[0]["output"])
    assert output["status"] == "SUCCEEDED"
    assert output["extracted"]["invoice_date"] == "2025-04-03"
    assert output["warnings"][0]["severity"] == "INFO"


def test_english_transcript_remains_on_textract(monkeypatch):
    raw = load_json(FIXTURES / "textract" / "transcript.json")
    labels = {
        "word-key-id": "Student ID", "word-key-name-1": "Student", "word-key-name-2": "Name",
        "word-key-school": "University", "word-key-year-1": "Academic", "word-key-year-2": "Year",
        "word-h11": "Course", "word-h12": "Code", "word-h21": "Course", "word-h22": "Name",
        "word-h31": "Credits", "word-h32": "", "word-h4": "Score", "word-24": "8.5",
    }
    for block in raw["Blocks"]:
        if block["Id"] in labels:
            block["Text"] = labels[block["Id"]]
    clients = install_clients(monkeypatch, item=dynamodb_item(document_type="TRANSCRIPT"), pages=[raw])
    handler.lambda_handler(sns_event(api="StartDocumentAnalysis"), None)
    output = json.loads(clients["stepfunctions"].success_calls[0]["output"])
    assert output["status"] == "SUCCEEDED" and not output["warnings"]
    assert output["extracted"] == load_json(FIXTURES / "expected" / "transcript.json")["extracted"]
    inspection = clients["dynamodb"].update_calls[0]["ExpressionAttributeValues"]
    assert inspection[":detected"] == {"S": "en"}
    assert inspection[":engine"] == {"S": "TEXTRACT"}
