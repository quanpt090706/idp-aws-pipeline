# idp-aws-pipeline

Hệ thống bóc tách hóa đơn / bảng điểm thông minh trên AWS - serverless, event-driven, có khả năng xử lý hàng nghìn tài liệu song song.

Đồ án môn **Điện toán đám mây** - Nhóm 6

---

## Tài liệu làm việc

- [Theo dõi tiến độ](PROGRESS.md)
- [Kế hoạch tổng thể](docs/ke-hoach-tong-the.md)
- [TV3: chạy OCR và benchmark tại máy](docs/local-ocr.md)
- [TV2: chạy local, AWS Academy và bàn giao](docs/tv2/README.md)
- [TV2: đối chiếu Bước 0–13](docs/tv2/IMPLEMENTATION_STATUS.md)

---

## Mô tả

Pipeline tự động nhận diện và trích xuất dữ liệu có cấu trúc từ file hóa đơn / bảng điểm scan (PDF, JPG, PNG), sử dụng **Amazon Textract** và kiến trúc serverless event-driven trên AWS.

Luồng xử lý chính:

```
Upload file → S3 → Lambda Validate → SQS → Workflow Starter → Step Functions → Textract (async) → Parse → DynamoDB + Email
```

---

## Kiến trúc hệ thống

```mermaid
flowchart TD
    U[User / Web Browser]

    subgraph FE[Frontend Layer]
        CF[CloudFront CDN]
        S3Web[S3 Static Website]
    end

    subgraph Auth[API and Auth Layer]
        APIGW[API Gateway]
        Cognito[Cognito User Pool]
    end

    subgraph Ingest[Ingestion Layer]
        S3Up[(S3 Upload Bucket)]
        LambdaV[Lambda – Validate]
        SQS[[SQS Queue]]
        DLQ[[Dead Letter Queue]]
    end

    subgraph Orch[Orchestration Layer]
        SFN{{Step Functions}}
        LambdaW[Lambda – Workflow Starter]
        LambdaS[Lambda – Start Job]
        Textract[Amazon Textract]
        SNS((SNS Topic))
        LambdaP[Lambda – Parse]
    end

    subgraph Data[Data Layer]
        DDB[(DynamoDB)]
        S3R[(S3 Processed)]
        SES[SES Email]
    end

    subgraph Ops[DevOps and Observability]
        IaC[Terraform / CDK]
        CICD[GitHub Actions]
        CW[CloudWatch]
        XRay[X-Ray]
    end

    U --> CF --> S3Web
    U --> APIGW --> Cognito
    APIGW -->|Presigned URL| S3Up
    S3Up -->|S3 Event| LambdaV --> SQS
    SQS -->|Retry fail| DLQ
    SQS --> LambdaW --> SFN --> LambdaS --> Textract
    Textract --> SNS --> LambdaP
    LambdaP --> DDB & S3R & SES
    CICD --> IaC
    SFN -.logs.-> CW
    LambdaP -.trace.-> XRay
```

---

## Công nghệ sử dụng

`infra/` là stack chung của dự án. `infra/tv2-dev` là stack kiểm thử riêng cho TV2, với workflow giả chỉ nhận input.
Không áp dụng hai stack vào cùng tài khoản AWS khi tên tài nguyên trùng nhau.

| Lớp               | Dịch vụ AWS                                          |
| ------------------ | ------------------------------------------------------ |
| Frontend & Hosting | S3 Static Website, CloudFront, AWS Certificate Manager |
| Auth & API         | Cognito User Pool, API Gateway, IAM                    |
| Ingestion          | S3, Lambda, SQS, Dead Letter Queue                     |
| Orchestration      | Step Functions, SNS                                    |
| AI / OCR           | Amazon Textract (Async API)                            |
| Data               | DynamoDB, S3                                           |
| Notification       | Amazon SES                                             |
| DevOps             | Terraform, GitHub Actions, CloudWatch, X-Ray (tùy chọn) |

### Triển khai root stack

Chạy từ gốc repo với Python 3.12. Lệnh build tạo `infra/build/aws-sdk-layer.zip` cho các Lambda dạng ZIP. Chạy lệnh này trước `terraform plan` hoặc `terraform apply`.

```powershell
python -m venv .venv
. .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python scripts/build_lambda_layer.py
Copy-Item infra/terraform.tfvars.example infra/terraform.tfvars
```

Điền `infra/terraform.tfvars` theo tài khoản AWS dùng để triển khai. Khi dùng `LabRole` của AWS Academy, Terraform không thêm được quyền vào role này. Cần xác nhận LabRole có `dynamodb:Query` trên index `GSI-user-created` của bảng Documents, và nếu bật X-Ray thì role của Lambda phải có `xray:PutTraceSegments`, `xray:PutTelemetryRecords`, còn role của state machine (LabRole hoặc `workflow_role_arn` tự cấp) phải có thêm `xray:GetSamplingRules` và `xray:GetSamplingTargets`. Khi dùng role tự cấp, Terraform không gắn các quyền này. X-Ray Active tracing mặc định tắt. Đặt `enable_xray = true` để bật tracing cho Lambda và state machine. Nếu điền `alert_email`, xác nhận đăng ký qua email SNS gửi đến địa chỉ đó.

```powershell
terraform -chdir=infra init
terraform -chdir=infra plan
terraform -chdir=infra apply
```

Sau khi build layer và chạy `init`, có thể chạy `terraform -chdir=infra test` với Terraform từ 1.11 để kiểm tra cấu hình bằng mock plan.

Sau khi apply, xuất `tv2_config` để chạy [TV2 preflight](docs/tv2/README.md#5-kiểm-tra-môi-trường-và-smoke-test-thật).

```powershell
New-Item -ItemType Directory -Force build/tv2 | Out-Null
terraform -chdir=infra output -json tv2_config |
    Out-File -Encoding utf8 build/tv2/aws-dev.json
```

Trong Git Bash, dùng lệnh sau.

```bash
mkdir -p build/tv2
terraform -chdir=infra output -json tv2_config > build/tv2/aws-dev.json
```

---

## Phân công nhiệm vụ

| Thành viên   | Vai trò             | Phụ trách chính                                                                              |
| -------------- | -------------------- | ----------------------------------------------------------------------------------------------- |
| Thành viên 1 | Frontend & Auth      | S3 Static Hosting, CloudFront, Cognito, Lambda sinh presigned URL, IAM/CORS, IaC phần frontend |
| Thành viên 2 | Ingestion & Queue    | S3 Event, Lambda Validate, SQS, Dead Letter Queue, cơ chế retry                               |
| Thành viên 3 | Core OCR / AI        | Textract async API, SNS callback, Lambda Parse, xử lý JSON kết quả                          |
| Thành viên 4 | Data & Orchestration | Step Functions state machine, DynamoDB schema + GSI, S3 Processed, SES                          |
| Thành viên 5 | DevOps & Infra       | Terraform/CDK toàn bộ hạ tầng, GitHub Actions CI/CD, CloudWatch Alarms, X-Ray               |

---

## Cấu trúc thư mục

```
./
├── frontend/               # Giao diện web (S3 + CloudFront)
├── lambdas/
│   ├── aws-sdk-layer/      # Phiên bản AWS SDK dùng chung cho các Lambda dạng ZIP
│   ├── document-api/       # API tài liệu và URL upload ký sẵn
│   ├── mock-worker/        # Worker giả để thử luồng điều phối
│   ├── notification/       # Gửi thông báo kết quả qua SES
│   ├── parse/              # Xử lý kết quả Textract
│   ├── start-job/          # Gọi Textract async
│   ├── validate/           # Kiểm tra file đầu vào
│   ├── vi_ocr/             # Lambda OCR tiếng Việt chạy từ container image
│   └── workflow-starter/   # SQS → Standard Step Functions (TV2)
├── infra/                  # Terraform cho stack chung
│   ├── modules/            # Module Terraform
│   ├── step_functions/     # Định nghĩa state machine (ASL JSON)
│   └── tv2-dev/            # Stack kiểm thử riêng cho TV2
├── tests/                  # Unit test và integration test
├── scripts/                # Build layer, preflight và smoke test
├── requirements-dev.txt    # Dependency local đã khóa phiên bản
├── docs/                   # Tài liệu kỹ thuật chi tiết
│   ├── flows/              # Sequence diagram từng luồng xử lý
│   │   ├── upload-flow.md
│   │   ├── textract-async-flow.md
│   │   └── error-handling-flow.md
│   ├── tv1/                # Hợp đồng API tài liệu
│   ├── tv2/                # Hướng dẫn kiểm thử và bàn giao ingestion
│   ├── tv4/                # Hợp đồng và hướng dẫn luồng điều phối
│   └── data-model.md       # DynamoDB schema + cấu trúc JSON Textract
└── README.md
```
