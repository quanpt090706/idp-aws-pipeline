# TV5 – Kiểm thử tải, phục hồi và chi phí AWS dev

**20/12/2026 · Singapore (ap-southeast-1) · Quân**<br>
Thử tải từ 22:39:51 đến 22:50:02 giờ Việt Nam (15:39:51–15:50:02 UTC). CSV dùng UTC. Để xem lại trên AWS, chọn ngày 20/12 và khoảng 22:35–22:55 UTC+7.

**Kết quả chính.** Cả 164 tệp đều có trạng thái cuối. Trong 160 lượt ảnh hóa đơn, 67 lượt được chấp nhận tự động và 93 lượt cần xem lại. Bốn tệp lỗi bị từ chối trước OCR. Lô lớn nhất gồm 50 tệp, xử lý xong trong 114,36 giây với tối đa 6 tệp đang xử lý. Chưa đo tải 50 tệp đồng thời hoặc điểm bão hòa.

![Thông lượng, độ trễ, số Lambda đồng thời và độ sâu hàng đợi](measurements/load.png)

## P0. Số đo trước thử tải

Lúc 22:33 ngày 20/12, nhóm đọc 7 ngày gần nhất từ cả hai đường dẫn CloudWatch Logs cũ và mới. Lọc dòng REPORT, loại trùng theo request ID, giữ số đo và thời gian. Các lần gọi thuộc nhiều phiên bản và loại tài liệu. Validate từng chạy với 128 MiB, hiện được cấp 256 MiB.

| Lambda | REPORT | Duration TB (ms) | p95 (ms) | Billed TB (ms) | Cấp / dùng tối đa (MiB) |
|---|---:|---:|---:|---:|---:|
| Document API | 219 | 536,41 | 2.802,72 | 578,31 | 128 / 98 |
| Validate | 59 | 1.656,84 | 5.403,12 | 1.909,59 | 128 hoặc 256 / 148 |
| Workflow Starter | 59 | 970,44 | 3.272,71 | 1.127,63 | 128 / 92 |
| vi-ocr | 25 | 24.383,54 | 149.177,93 | 25.483,40 | 3.008 / 1.732 |
| Start Job | 10 | 2.366,10 | 2.945,87 | 2.781,50 | 128 / 90 |
| Parse | 10 | 2.269,46 | 2.932,98 | 2.749,40 | 256 / 100 |
| Notification | 28 | 417,16 | 871,59 | 673,25 | 256 / 88 |

[410 dòng REPORT tổng hợp theo hàm](measurements/baseline.csv). CloudWatch ghi 12 lượt gọi Parse, trong đó có 3 lỗi, nhưng chỉ đọc được 10 REPORT. Bảng tính trên 10 mẫu có đủ thông số. Textract có 5 lượt StartExpenseAnalysis và 5 lượt StartDocumentAnalysis thành công trong cửa sổ theo dõi. Lịch sử quy trình trước đo có các nhánh 7, 8 và 9 trạng thái. Kiểm tra 25 lượt gần nhất, không suy rộng số bước của một nhánh cho mọi tài liệu.

| Tài nguyên | Trước thử | Sau thử |
|---|---:|---:|
| S3 Upload | 25 đối tượng, 9.318.832 byte | 189 đối tượng, 18.049.957 byte |
| S3 Results | 28 đối tượng, 2.322.241 byte | 188 đối tượng, 3.010.719 byte |
| ECR | 2 ảnh, tổng 1.828.639.005 byte | Không đổi |
| DynamoDB Documents | 29 bản ghi, 44.013 byte | DescribeTable vẫn báo cùng giá trị do thống kê cập nhật chậm |
| DynamoDB JobCallbacks | 9 bản ghi, 9.762 byte | Không đổi theo DescribeTable |

S3 được tính bằng cách cộng Size của các đối tượng hiện hành. DynamoDB được kiểm chứng riêng bằng BatchGetItem theo khóa từng tệp thử. Không dùng chênh lệch ItemCount để suy ra số tệp trong lô.

## P1. Giám sát và giới hạn

Đã tạo [dashboard idp-dev-pipeline](https://ap-southeast-1.console.aws.amazon.com/cloudwatch/home?region=ap-southeast-1#dashboards/dashboard/idp-dev-pipeline) bằng [Terraform](../../infra/dashboard.tf). Có 8 biểu đồ theo phút, gồm Lambda đồng thời, throttling, độ sâu và tuổi thông điệp, trạng thái workflow, p95, lỗi Lambda và hàng đợi lỗi. Đặt thời gian tuyệt đối để xem lại. Dashboard mặc định chỉ hiển thị 3 giờ gần nhất.

Tài khoản có 10 đơn vị đồng thời Lambda chưa dự trữ, dùng chung trong vùng. Nguồn SQS của Starter nhận tối đa 5 thông điệp/lô và giới hạn 5 lượt Starter đồng thời. Starter khởi chạy Step Functions rồi kết thúc, nên giới hạn này không khống chế tổng số vi-ocr. Nhóm đặt cửa sổ ở máy gửi tối đa 6 tệp đang xử lý. Các Lambda khác vẫn có thể chạy cùng lúc.

## P2–P4. Cách tạo tải và kết quả

Dùng 16 ảnh JPEG giả lập thuộc nhóm scan trong bộ mẫu [OCR tiếng Việt](../../scripts/ocr_benchmark/README.md), gồm hóa đơn VAT, bán lẻ, dịch vụ và phiếu thanh toán. Lặp các ảnh theo thứ tự cố định, mỗi lần tạo mã tài liệu mới, chọn vi và DMY. Tạo tài khoản Cognito tạm, đăng nhập, gọi POST /documents rồi PUT lên URL S3 có chữ ký. Validate, SQS, Starter, Step Functions, Lambda vi-ocr, S3 và DynamoDB chạy thật.

Đã thêm tạm nhánh riêng theo mã người dùng thử. Nhánh sao chép các bước xử lý hóa đơn, kết thúc sau ghi kết quả, chặn chuyển sang Textract và bỏ qua cả hai bước gửi email. Trên nhánh lỗi chung có thêm kiểm tra tài khoản trước bước gửi thư lỗi, các tài khoản thường giữ đích gửi hiện có. Sau mỗi đợt, khôi phục workflow và xóa tài khoản tạm. Lần kiểm tra cuối khôi phục cả khoảng trắng của JSON gốc, Terraform plan báo không còn thay đổi. Không dùng bài thử này để kết luận về tải Textract, SES, trình duyệt hay lưu lượng GET của giao diện.

| Tệp/lô | Song song tối đa | Lặp | Tổng | Tự động | Cần xem lại | p50 (s) | p95 (s) | TB cả lô (s) | Tệp/phút |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1 | 3 | 3 | 0 | 3 | 16,74 | 34,66 | 21,12 | 2,84 |
| 5 | 5 | 3 | 15 | 3 | 12 | 13,44 | 33,25 | 25,14 | 11,93 |
| 10 | 6 | 3 | 30 | 15 | 15 | 13,44 | 23,68 | 32,04 | 18,73 |
| 20 | 6 | 3 | 60 | 24 | 36 | 13,18 | 18,41 | 51,67 | 23,22 |
| 50 | 6 | 1 | 50 | 24 | 26 | 12,15 | 15,18 | 114,36 | 26,23 |

[Theo lô](measurements/batches.csv) · [Theo lần lặp](measurements/runs.csv) · [Từng yêu cầu](measurements/requests.csv) · [CloudWatch theo phút](measurements/metrics.csv)

- Độ trễ từng tệp tính từ khi bắt đầu POST đến lần đầu đọc thấy trạng thái cuối bằng DynamoDB nhất quán mạnh, thăm dò mỗi 1,5 giây cộng độ trễ mạng. Thời gian chờ tại máy gửi nằm ở cột client_queue_s. Với lô 50, tệp cuối đợi 99,39 giây trước khi bắt đầu POST.
- p50 và p95 dùng hạng làm tròn lên trên tất cả tệp cùng mức. Thông lượng bằng 60 × tổng số tệp chia tổng thời gian các lô, có tính cả chờ tại máy gửi. Lô 1 chỉ có ba quan sát nên p95 bằng giá trị lớn nhất. Khác biệt mẫu, khởi tạo và mức tái sử dụng môi trường khiến p95 giảm ở lô lớn. Dữ liệu chưa đủ để kết luận tăng tải làm xử lý nhanh hơn.
- Đỉnh đồng thời theo phút của vi-ocr là 6, Starter là 3. Không quan sát thấy throttling trên các Lambda tham gia. SQS báo tối đa 0 tin chờ và 1 tin đang xử lý tại các điểm lấy mẫu. SQS cung cấp số gần đúng, có thể bỏ sót đỉnh ngắn. Bài thử chưa tạo được tồn đọng kéo dài hay kích hoạt cảnh báo chờ 300 giây. Lô 50 chỉ chạy một lần có giới hạn, chưa phải thử đột biến 50 tệp đồng thời.

## P5. Cô lập lỗi và phục hồi

Lô hỗn hợp gồm 6 tệp với 3 tác vụ song song. Sau 25,18 giây, hai ảnh hợp lệ đạt SUCCEEDED và NEEDS_REVIEW. Cả bốn bản ghi sau đều không có mã execution.

| Đầu vào | Kết quả Validate |
|---|---|
| PDF hỏng | PDF_CORRUPT |
| PDF khóa mật khẩu | PDF_ENCRYPTED |
| JPEG khai báo là PDF | CONTENT_MISMATCH |
| PDF rỗng | FILE_EMPTY |

Thử phục hồi trên hai hàng đợi SQS tạm biệt lập. Gửi một thông điệp giả, phía nhận cố ý không xóa trong 5 lần nhận. SQS chuyển sang DLQ sau 18,49 giây. Khi phía nhận sẵn sàng, dùng StartMessageMoveTask đưa tin về nguồn, đọc và so sánh nội dung rồi xác nhận bằng DeleteMessage. Từ lúc quan sát ở DLQ đến lúc xử lý lại xong là 6,52 giây, gồm cả thời gian chờ chủ động. Tác vụ COMPLETED. Đã kiểm tra hai hàng đợi không trả thêm tin và xóa cả hai. [Kết quả phục hồi](measurements/recovery.json).

Thử riêng dùng visibility timeout 3 giây để rút ngắn bài đo. Dev dùng 180 giây. Đây là phép thử cơ chế SQS với trình nhận mô phỏng, chưa kiểm chứng thời gian khôi phục của toàn bộ Starter trên hàng đợi dùng chung. Sau lô lỗi, số đọc gần đúng của hàng đợi chính còn 1, khi kiểm tra lại cả ba hàng đợi dev đều về 0.

## P6. Đối chiếu đầu ra

Kiểm tra [160 lịch sử Step Functions](measurements/workflows.csv) theo ARN của từng kết quả. Mỗi execution thành công có 7 trạng thái đi qua, 1 lần lập lịch Lambda xử lý ảnh và không đi qua trạng thái gửi thư hay Textract. Thời gian riêng của workflow có trung bình 7,79 giây, p50 7,31 giây và p95 10,56 giây. Dữ liệu CloudWatch ghi nhận 157 lượt Starter cho 160 tài liệu vì Starter có thể nhận theo lô.

| Trường | Khớp theo lượt | Khớp theo mẫu riêng biệt |
|---|---:|---:|
| Nhà cung cấp | 160/160 | 16/16 |
| Tổng tiền | 160/160 | 16/16 |
| Ngày hóa đơn | 67/160 | 8/16 |

[So khớp từng mẫu](measurements/accuracy.csv). So sánh tên sau chuẩn hóa Unicode, chữ hoa/thường và khoảng trắng, tổng tiền sau bỏ đuôi .0, ngày ở dạng chuẩn. Cả 67 lượt tự động chấp nhận đều khớp ba trường. Trong 93 lượt ngày thiếu hoặc sai, 47 lượt có AMBIGUOUS_DATE, 46 lượt có DATE_ORDER_MISMATCH. Sáu lượt có thêm LOW_CONFIDENCE. Các lượt này đều vào NEEDS_REVIEW. Lặp cùng mẫu và áp đặt DMY làm tỷ lệ theo lượt phụ thuộc vào cơ cấu mẫu. Không dùng tỷ lệ này làm độ chính xác tổng quát của VietOCR.

## P7. Chi phí và bàn giao

| Khoản | Phép tính | USD trước ưu đãi |
|---|---|---:|
| Lambda | 645 REPORT, tổng 3.566,0165 GB-giây × 0,0000166667 + 645 × 0,0000002 | 0,05956 |
| Step Functions | 160 × 7 × 0,000025 | 0,02800 |
| API Gateway | 164 POST × 0,00000125 | 0,000205 |
| Cộng ba dịch vụ | Theo số đo và đơn giá Singapore | **0,08777** |
| Truy vấn Cost Explorer riêng | Một lần trên chế độ xem thanh toán chính | 0,01 |

Chi phí tính từ [REPORT trong đợt đo](measurements/during.csv) và [đơn giá](measurements/prices.csv). Chưa cộng S3, DynamoDB, SQS, log, dữ liệu truyền, chi phí lưu giữ và công cụ giám sát. Không dùng tổng trên làm hóa đơn. vi-ocr dùng 3.008 MiB, trung bình tính phí 7,531 giây, p95 thực thi 10,354 giây và đỉnh bộ nhớ 2.047 MiB. Truy vấn trạng thái trực tiếp vào DynamoDB cũng tiêu thụ lượt đọc.

Cost Explorer trả Estimated=true trước bài thử, toàn tài khoản từ 01–20/12/2026, UnblendedCost theo SERVICE và RECORD_TYPE. Usage 0,0112017607 USD, Credit −0,0112020461 USD, sau làm tròn khoảng 0,00 USD. Riêng ECR 0,004867438 USD và SES 0,00256 USD trước credit. Không phân bổ toàn bộ số tiền cho IDP vì còn dịch vụ ngoài dự án. Số sau bài thử cần chờ AWS cập nhật. Không xác minh được số dư credit từ ảnh ngân sách.

- **TV2** dùng phần P5 cho mục 4.6, giữ nguyên phân biệt timeout 3 giây và 180 giây.
- **TV3** dùng bảng lô, CSV và biểu đồ cho mục 4.3, ghi đúng số tệp song song và bộ mẫu lặp.
- **TV4** dùng workflow làm minh chứng điều phối. Phần SES và Textract cần kết quả nghiệm thu riêng.
- **TV5** đã cập nhật mục 3.11 và 4.4 trong TV5_Quan.docx. Các bảng theo quy mô vẫn là mô hình giả định 40 lượt API, có SES, dùng dữ liệu trước thử cho các hàm phụ, thời gian vi-ocr từ ảnh đo được và một giây giả định cho PDF có chữ. Chi phí thử thực tế có phạm vi khác.

## Xem lại bằng terminal và AWS Console

Chạy ở thư mục gốc với profile được cấp quyền. Trên Console chọn Singapore, ngoại trừ Billing. Các lệnh chỉ đọc bên dưới truy vấn AWS tại thời điểm chạy, dữ liệu lịch sử phụ thuộc thời hạn lưu. Không gửi log gốc, ARN, email hay URL ký cho nhóm.

| Nội dung | Terminal | Giao diện AWS |
|---|---|---|
| Bảng lô và p95 từng tệp | `column -s, -t docs/tv5/measurements/batches.csv` hoặc `cat` | Dữ liệu máy gửi, Console không có số đo từ trước khi POST. CloudWatch chỉ có từng dịch vụ. |
| REPORT Lambda | Lệnh 1 bên dưới | CloudWatch → Logs → Log groups → /idp/dev/lambda/vi-ocr → Search all log streams → REPORT. Dữ liệu cũ ở /aws/lambda/idp-dev-vi-ocr. |
| Lambda và giới hạn | `aws lambda get-account-settings --query AccountLimit.UnreservedConcurrentExecutions` | Lambda → Concurrency hoặc Account settings. Chọn Functions → hàm → Monitor để xem Invocations, Duration, Errors, Throttles. |
| Dashboard | `aws cloudwatch get-dashboard --dashboard-name idp-dev-pipeline --query DashboardName` | CloudWatch → Dashboards → idp-dev-pipeline. |
| Workflow | Lệnh 2 | Step Functions → State machines → idp-dev-pipeline-orchestrator → Executions → chọn lượt chạy → Events. Tìm BenchInspectInvoice trong lịch sử. |
| SQS | Lệnh 3 | SQS → Queues → idp-dev-processing-queue → Monitoring. Chọn idp-dev-ingestion-dlq để xem hàng đợi lỗi dev. Hai hàng đợi thử đã xóa. |
| S3 và DynamoDB | Lệnh 4 | S3 → Buckets → bucket upload hoặc results → Metrics. DynamoDB → Tables → idp-dev-documents → Overview. Thống kê dung lượng có độ trễ. |
| ECR | Lệnh 5 | ECR → Private repositories → kho vi-ocr → Images → Size. Đối chiếu digest với Lambda → vi-ocr → Image. |
| Textract | `aws cloudwatch list-metrics --namespace AWS/Textract --metric-name SuccessfulRequestCount` | CloudWatch → Metrics → All metrics → Textract. Chọn thao tác Start, thống kê Sum. Lệnh này chỉ liệt kê các chuỗi có thể truy vấn. |
| Budget và thông báo | Lệnh 6 | Billing and Cost Management → Budgets → idp-monthly → Alerts, Actions và Email verification. |
| Chi phí thực tế | `scripts/tv5_bill.py` dùng GetCostAndUsage có phí | Billing → Cost Explorer → 01–20/12/2026 → Unblended costs → Group by Service. Đối chiếu Charge type, Credits và Bills. |

```bash
export AWS_PROFILE=idp-dev AWS_DEFAULT_REGION=ap-southeast-1
# 1. Ví dụ xem các REPORT còn lưu, 7 ngày gần nhất.
aws logs tail /idp/dev/lambda/vi-ocr --since 7d --filter-pattern '"REPORT RequestId"' --format short
# 2. Danh sách gần nhất, chỉ in trạng thái và thời điểm.
aws stepfunctions list-executions --state-machine-arn "$(terraform -chdir=infra output -raw step_functions_arn)" --max-items 10 --query 'executions[].[status,startDate,stopDate]' --output table
# 3. Đây là số liệu hiện tại. Muốn xem lịch sử, mở Dashboard.
aws sqs get-queue-attributes --queue-url "$(terraform -chdir=infra output -raw sqs_processing_queue_url)" --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible ApproximateNumberOfMessagesDelayed
# 4. Cộng kích thước các đối tượng hiện hành, không in tên tệp.
for key in s3_upload_bucket_name s3_results_bucket_name; do
  aws s3api list-objects-v2 --bucket "$(terraform -chdir=infra output -raw "$key")" --query '[length(Contents),sum(Contents[].Size)]' --output json
done
aws dynamodb describe-table --table-name idp-dev-documents --query 'Table.[ItemCount,TableSizeBytes]'
# 5. Dung lượng theo byte.
repo=$(terraform -chdir=infra output -raw vi_ocr_repository_url)
aws ecr describe-images --repository-name "${repo#*/}" --query 'imageDetails[].[imagePushedAt,imageSizeInBytes]'
# 6. Budget và số hành động tự động.
account=$(aws sts get-caller-identity --query Account --output text)
aws budgets describe-budget --region us-east-1 --account-id "$account" --budget-name idp-monthly --query 'Budget.[BudgetLimit,CalculatedSpend]'
aws budgets describe-budget-actions-for-budget --region us-east-1 --account-id "$account" --budget-name idp-monthly --query 'length(Actions)'
```

## Lệnh đã dùng và cách tái lập

Các lệnh ghi AWS chỉ dành cho một đợt thử mới khi nhóm đã chốt chi phí và không triển khai song song. Chạy từng bước sau khi xem kết quả bước trước. Giữ riêng các tệp trong build/bench. Lưu trữ thư mục cũ trước đợt đo mới vì script tổng hợp đọc mọi tệp cùng tiền tố. Không di chuyển checkpoint workflow-private.json khi còn phiên chạy. Kho mã chỉ cần các tệp tổng hợp trong measurements.

```bash
# P0. Cần Python 3.12, môi trường dự án, Terraform state dev và AWS profile idp-dev.
.venv/bin/python scripts/tv5_measure.py before
.venv/bin/python scripts/tv5_prices.py
# Tùy chọn có phí. Đợt này chỉ gọi một lần, script từ chối ghi đè bill.json.
.venv/bin/python scripts/tv5_bill.py --one-paid-query

# P1. Biến bật dashboard nằm trong infra/dashboard.auto.tfvars (Git bỏ qua).
# Nội dung duy nhất là enable_dev_dashboard = true. Giữ trên máy deploy.
terraform -chdir=infra test -filter=tests/root.tftest.hcl -no-color
terraform -chdir=infra plan -input=false -out=dash.tfplan
terraform -chdir=infra show dash.tfplan
# Lần đầu chỉ tạo aws_cloudwatch_dashboard.pipeline[0]. Bỏ qua nếu đã có.
terraform -chdir=infra apply dash.tfplan

# P2. Máy đo có sẵn ảnh và thư viện trong build/p13.HkwdQoiI/deps.
# Máy mới cài pycognito, requests, pymupdf, Pillow, boto3, matplotlib.
# Chỉ sinh bộ mẫu nếu chưa có ground_truth.json.
test -f tests/samples/ocr/benchmark_vi/ground_truth.json || .venv/bin/python scripts/ocr_benchmark/generate.py --seed 20261216 --per-group 4
export PYTHONPATH=build/p13.HkwdQoiI/deps
.venv/bin/python scripts/tv5_load.py fixtures

# P3–P5. Các lệnh này có ghi dữ liệu và phát sinh chi phí.
.venv/bin/python scripts/tv5_load.py load --confirm-dev-write
.venv/bin/python scripts/tv5_metrics.py
# Chỉ tiếp tục sau khi đủ 108 kết quả, không lỗi/throttling và hàng đợi trống.
.venv/bin/python scripts/tv5_load.py burst --confirm-dev-write
.venv/bin/python scripts/tv5_load.py fault --confirm-dev-write
.venv/bin/python scripts/tv5_recovery.py --confirm-isolated-test

# P6–P7. Kiểm tra dữ liệu, xuất CSV và biểu đồ.
unset PYTHONPATH
.venv/bin/python scripts/tv5_check_results.py
.venv/bin/python scripts/tv5_history.py
.venv/bin/python scripts/tv5_measure.py after
.venv/bin/python scripts/tv5_metrics.py
.venv/bin/python scripts/tv5_export.py
python3 scripts/tv5_charts.py
terraform -chdir=infra plan -input=false -detailed-exitcode
```

Các lệnh trên dùng tên script đã lưu trong repo. Trong phiên đo có dùng script điều phối cục bộ tại build/bench để kiểm tra điều kiện trước khi chuyển bước, tên script truy vấn Billing ban đầu là bill.py. Lần thử đầu dừng trước khi tải lên vì dùng sai tên output Terraform của SQS, sau đó sửa thành sqs_processing_queue_url. Sau khi chạy, phát hiện Terraform phân biệt định dạng JSON nên đã phục hồi nguyên văn từ state sau khi kiểm tra hai cấu trúc giống nhau. Script tải đã cập nhật để lưu và phục hồi chuỗi gốc.

Nếu tiến trình bị ngắt và còn checkpoint, kiểm tra phiên đã dừng, rồi dùng `PYTHONPATH=build/p13.HkwdQoiI/deps .venv/bin/python scripts/tv5_load.py restore --confirm-dev-write`. Không áp dụng khi có người khác đang triển khai. Kiểm tra lại Terraform, Cognito và SQS. Không xóa dữ liệu của nhóm. Trong lần đo này, ảnh giả lập, kết quả và hồ sơ tài liệu vẫn còn trên AWS để đối chiếu. Các tài khoản thử đã xóa nên không mở lại được chúng qua giao diện Document Studio.

## Budget và xác minh người nhận

Đã đọc idp-monthly với giới hạn 10 USD/tháng, actual 0,011 USD, dự báo 0,022 USD và 0 Budget Actions. Budget không tự khóa hệ thống. AWS cho biết [dữ liệu ngân sách chi phí có thể cập nhật cách nhau 8–12 giờ](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html). [Budget Actions](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-controls.html) cần cấu hình riêng. Tín dụng 160 USD do chủ tài khoản cung cấp cần đối chiếu ngày hết hạn, dịch vụ áp dụng và số dư ở Billing → Credits.

Ảnh chụp cho thấy 0/5 địa chỉ đã xác minh. Ở Email verification, chọn Resend verification cho đúng người, kiểm tra thư rác và xác nhận trong 12 giờ. Kiểm tra lại Verified. Nếu vẫn Pending, kiểm tra quyền IAM hoặc SCP theo [hướng dẫn AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-email-recipients.html). Việc xác nhận SNS cho cảnh báo CloudWatch và xác minh SES độc lập với bước này. Chưa gửi lại thư hay sửa budget.

Nguồn bổ sung gồm [giá Cost Explorer](https://aws.amazon.com/aws-cost-management/aws-cost-explorer/pricing/), [giá CloudWatch](https://aws.amazon.com/cloudwatch/pricing/) và [cách đọc hóa đơn](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/getting-viewing-bill.html). Khi nộp báo cáo, chụp màn hình đã che mã tài khoản, địa chỉ và thông tin định danh.
