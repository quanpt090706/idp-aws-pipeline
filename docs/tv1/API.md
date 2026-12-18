# TV1 document API contract

The `feature/tv1-document-api` branch adds an API Gateway HTTP API, a Cognito
user pool and public OAuth client, a Python Lambda, and private S3 + CloudFront
frontend hosting. Terraform resources are in `infra/tv1.tf`. No AWS resources
are created merely by checking out this branch.

## Authentication

The browser uses Cognito authorization code with PKCE. Send the **ID token** in
`Authorization: Bearer <token>` to every document endpoint. API Gateway checks
issuer, audience, signature and expiry; the Lambda uses the verified `sub` claim
as `user_id`. The Lambda returns 401 if called without that claim. The API has
no public document route.

## Create document and obtain upload URL

`POST /documents`

```json
{"file_name":"hoa-don.pdf","document_type":"INVOICE","content_type":"application/pdf","language":"vi","date_order":"DMY"}
```

`document_type` is `INVOICE` or `TRANSCRIPT`. Extensions PDF, JPG, JPEG and PNG
are accepted with matching `Content-Type` (`application/pdf`, `image/jpeg`,
`image/png`). A file name is at most 255 characters and cannot contain a slash,
backslash or control character. Each call creates a new UUID document ID and a
conditional DynamoDB record with `status=UPLOAD_PENDING`, `PK=USER#<sub>`,
`SK=DOC#<document_id>`, and key
`uploads/<sub>/<document_id>/<file_name>`. The record is written before the URL
is returned. TV2 validates actual content and the 10 MiB maximum after upload.
The browser should check file size (1 byte to 10 MiB) before this request.

The two hints are independent. Each defaults to `AUTO` when omitted.
`language` accepts `AUTO`, `vi` or `en`. `date_order` accepts `AUTO`, `DMY`,
`MDY` or `YMD`. Invalid values (including null and empty strings) return HTTP
400 with `INVALID_LANGUAGE` or `INVALID_DATE_ORDER`. A hint alone cannot
resolve an ambiguous numeric date.

Response `201`:

```json
{
  "document": {"document_id":"...","document_type":"INVOICE","file_name":"hoa-don.pdf","requested_language":"vi","requested_date_order":"DMY","status":"UPLOAD_PENDING","created_at":"...","updated_at":"..."},
  "upload_url":"https://...",
  "upload_method":"PUT",
  "upload_headers":{"Content-Type":"application/pdf","If-None-Match":"*"},
  "expires_in":900
}
```

Send the exact returned headers with the `PUT` body directly to S3. The signed
`If-None-Match: *` prevents replacing an existing object at the key. Do not log
or persist `upload_url`; it is a short-lived credential. If the PUT fails, the
client may request a new document/URL. Pending records from abandoned uploads
remain until a separately agreed cleanup policy is implemented.

## Read documents

- `GET /documents?limit=20&cursor=...` returns `{documents:[],next_cursor:null}`.
  Limit is 1–100. The opaque cursor is scoped to the authenticated user.
  The list is ordered by `created_at` descending via `GSI-user-created`.
  New records store `created_at` as fixed-width UTC (`YYYY-MM-DDTHH:MM:SS.ffffffZ`), so string
  order equals time order between them. Records written before this change may lack the
  fractional part; within the same second such a row (`...10:00:00Z`) sorts ahead of a newer
  `...10:00:00.123456Z` row. Rewrite legacy `created_at` values if strict order matters for old data.
  Cursors issued before this change (`{PK,SK}` only) are rejected with `400 INVALID_CURSOR`;
  the browser must reload the first page. With AWS Academy `LabRole`, confirm the role allows
  `dynamodb:Query` on `<documents table ARN>/index/GSI-user-created` before deploying.
- `GET /documents/{document_id}` returns `{document:{...}}` or 404, including
  for another user's document.

Both operations query `PK=USER#<sub>`; there is no table scan or client-supplied
`user_id`. List rows contain `document_id`, `document_type`, `file_name`,
`status`, `created_at`, `updated_at` and optional `reject_reason`. Detail also
contains `confidence`, `warnings` and `extracted` when present. TV4 currently
stores `warnings` and `extracted` as JSON strings; this API decodes them into an
array and object. The API does not expose S3 keys, raw Textract data, or
`reject_detail`. Terminal statuses are `SUCCEEDED`, `NEEDS_REVIEW`, `FAILED`,
`REJECTED`. The UI maps TV2's `reject_reason` to a friendly message.

Both views include `requested_language` and `requested_date_order` (default
`AUTO` on older records). Parse adds `detected_language`, `detected_document_type`,
`effective_language` and `ocr_engine`. Detection can return `UNKNOWN` or `MIXED`.
The language used for cross-checking is then `UNKNOWN`. The engine is `TEXTRACT` by default. With the invoice
container enabled it can also be `PDF_TEXT`, `VIETOCR` or `PDF_TEXT+VIETOCR`.
A native text-only PDF has no OCR score and requires manual confirmation. When an invoice date needs confirmation, `invoice_date` is
null and the warning includes `raw_value` and any valid ISO `candidates`.

## Review and confirmation

Both endpoints use the authenticated owner's partition and accept only documents in
`SUCCEEDED` or `NEEDS_REVIEW`. A missing or foreign document returns 404. Other
processing states return 409 (`NOT_REVIEWABLE`).

- `GET /documents/{document_id}/original` returns `url` and `expires_in`. Open the
  presigned S3 URL in a new tab within 300 seconds. Never persist the URL.
- `POST /documents/{document_id}/confirm` submits a complete replacement for the
  current human-confirmed fields. Pass `review_version` from the latest detail
  response, defaulting to 0 for the first confirmation.

```json
{
  "review_version": 0,
  "confirmed": {
    "vendor_name": "An Phú",
    "invoice_date": "2025-04-03",
    "currency": "VND",
    "total_amount": 250000,
    "items": [{"description":"Giấy","quantity":2,"unit_price":125000,"amount":250000}]
  }
}
```

Invoice confirmation requires a vendor, ISO date, three-letter uppercase currency
and total. Each supplied item needs a description and amount. Optional fields
include invoice number, subtotal, tax, quantity and unit price. Amounts are
nonnegative JSON numbers. The API checks line amounts, item sums and subtotal
plus tax when possible. The simple model has no separate discounts or shipping.
Transcripts require student ID, name and at least one subject with code, name
and numeric score. Omit OCR confidences and server metadata from the request.

A successful response returns the detail document with `confirmed`, `confirmed_by`
(Cognito sub), `confirmed_at` and incremented `review_version`. The API keeps the
latest confirmed copy alongside the unchanged OCR `extracted`, `warnings`,
`confidence` and automatic `status`. Lists include the confirmation time and
version. An outdated version returns 409 (`STALE_REVIEW`). Invalid fields return
400 (`INVALID_CONFIRMATION`) with an `issues` array containing field paths.
The stored confirmation is limited to 150,000 UTF-8 bytes to leave room for OCR
on the same DynamoDB item.

## Integration and deployment

1. Review the TV2 key/record contract in `docs/tv2/CONTRACT.md` and agree with
   TV4 on the final detail response shape. Parser fixtures use `vendor_name`,
   while `docs/data-model.md` has an older `vendor` example.
2. Create the ignored `infra/build/` directory for Lambda ZIP artifacts, then
   run `terraform -chdir=infra init`, `terraform -chdir=infra validate`, and
   inspect `terraform -chdir=infra plan` with the correct AWS account and lab
   role configuration. Do not commit `terraform.tfvars` or state files.
3. Apply the reviewed plan in the intended account. Terraform outputs provide
   the API URL, Cognito domain/client ID, frontend bucket and CloudFront URL.
4. Build the frontend with these outputs, sync `frontend/dist/` to the private
   frontend bucket and invalidate CloudFront. See `frontend/README.md` in the
   frontend PR.
5. Verify login, upload, TV2 validation, TV4 status updates and ownership with
   real AWS resources. Local Moto tests do not establish deployed behavior.

The standalone Lambda role has DynamoDB Put/Get/Query/Update, S3 PutObject/GetObject on
`uploads/*`, and basic logging when `use_lab_role=false`. In an AWS Academy lab,
`use_lab_role=true` uses the supplied LabRole ARN; its permissions must be
checked in that account. S3 Upload CORS allows PUT from the CloudFront origin
and localhost:5173, and the API allows GET/POST from those origins.
