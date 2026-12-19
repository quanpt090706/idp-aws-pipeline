# TV2 — đối chiếu đầy đủ với hướng dẫn

Mã TV2 đã merge vào `main` qua các commit `19eef25` và `4948c24`.
Chạy lệnh từ gốc repo, ví dụ `D:\aws_ck`. Bộ test Python chạy trực tiếp trên Windows và Linux.
Stack chung nằm trong `infra/`. Hướng dẫn [xuất `tv2_config`](README.md#4-terraform-local-và-môi-trường-dev) dùng cho preflight và smoke test.
Smoke test toàn hệ thống còn chờ tài khoản hoặc lab AWS đủ quyền.

## Bằng chứng local từ lần rà soát trước

Số liệu kiểm thử mới nhất đã xác minh được ghi trong [PROGRESS.md](../../PROGRESS.md) hoặc PR liên quan.

| Kiểm tra | Kết quả thực tế |
| --- | --- |
| `.venv/Scripts/python.exe -m pytest -q --junitxml=build/tv2/test-results.xml` | Kết quả lượt chạy được lưu trong `build/tv2/test-results.xml`. |
| `.venv/Scripts/python.exe -m pip check` | No broken requirements found |
| Moto S3 → Validate → SQS → Starter → Standard | Kiểm tra tên thông thường và tên bắt đầu bằng dấu chấm. Mỗi tài liệu có một execution khi phát lại event trong Moto. |
| Build ZIP kèm SDK cho `infra/tv2-dev` | Thành công; đối chiếu source, CRC, SHA256/kích thước với `build/tv2/manifest.json`; import từng ZIP bằng Python 3.13 với `-S` không dùng site-packages đều đạt |
| Terraform 1.13.5 / hashicorp/aws 6.72.0 | Tải cục bộ; SHA256 binary và chữ ký provider đã được kiểm tra |
| `terraform -chdir=infra/tv2-dev validate` | Success! The configuration is valid |
| `terraform -chdir=infra/tv2-dev test` | Mock plan kiểm tra ARN không qualifier, alias và version. |
| Preflight chạy với config mẫu còn trống | BLOCKED rõ tên các trường thiếu, chưa truy cập AWS |
| Preflight sau review | Kiểm tra suffix filter, PK/SK kiểu String, giới hạn 10485760 byte, partial batch trên mọi mapping đang bật và visibility gồm batch window. Nếu thiếu env giới hạn file, preflight dùng mặc định runtime. |
| Probe sau review | Kiểm tra phân trang và phân loại role ứng viên bằng response IAM tự dựng. |
| Smoke tooling sau review | Dùng client, file và đồng hồ giả để kiểm tra input, giữ lỗi đã thấy và quét lần cuối sau deadline khi API chậm. |
| Alarm sau review | Mock plan xác nhận lỗi/hàng lỗi dùng 1/2 kỳ; tuổi queue dùng 2/2 kỳ với ngưỡng 300 giây |

## Lịch sử kiểm tra AWS ở phiên trước

Các dòng dưới ghi lại phiên lab ngày 07/11/2026. Lượt sửa local này không gọi API AWS thật,
không tạo tài nguyên và không kiểm tra lại credentials/quyền/trạng thái tài nguyên hiện tại.

| Kiểm tra trước đây | Kết quả ghi nhận trong phiên đó |
| --- | --- |
| Profile `academy-lab` / STS | Xác nhận account Sandbox, region `us-east-1` và identity tạm `assumed-role/voclabs/...`; account ID/ARN cũ không dùng làm cấu hình TV5, không ghi credential vào repo/log |
| Probe chỉ đọc Cloud Foundations Sandbox | Các API liệt kê của S3, DynamoDB, SQS, Lambda, Step Functions và CloudWatch đọc được; chưa có role Step Functions đã xác minh dùng được. Cần chạy lại probe đã sửa trong session hợp lệ |
| Terraform plan AWS thật | 30 add, 0 change, 0 destroy; consumer SQS tắt và workflow để trạng thái chờ TV4 |
| Terraform apply AWS thật | Bị policy lab chặn: thiếu `dynamodb:CreateTable` và explicit deny `s3:GetBucketObjectLockConfiguration` |
| Khôi phục apply dang dở | Chỉ một bucket rỗng đã kịp tạo; destroy-plan 0 add/0 change/1 destroy đã chạy thành công, Terraform state trở lại trống |

Lần rà soát trước dùng Python 3.13.14 cho test local. Lambda dùng Python 3.12.
Layer AWS SDK của stack chung được build bằng `python scripts/build_lambda_layer.py` với wheel Linux x86_64 cho Python 3.12.
Test Moto dùng dữ liệu giả/magic bytes; cần mẫu PDF/JPG/PNG ẩn danh thực sự đọc được để test AWS/OCR.

## Kiểm thử thật trên AWS ngày 19/12/2026

Stack `idp-dev` của nhóm ở ap-southeast-1. Chỉ cập nhật Lambda `idp-dev-validate` (code từ commit `e9a3dcb`,
pypdf đóng gói kèm) bằng `aws lambda update-function-code`, rồi tăng bộ nhớ 128 → 256 MB bằng
`aws lambda update-function-configuration`. Không chạy Terraform vì state nằm trên máy người triển khai. Bản cũ được tải về trước khi cập nhật để khôi phục nếu cần.

Chỉ chạy các ca bị từ chối để không gọi Textract. Mỗi ca tạo bản ghi `UPLOAD_PENDING`, upload lên bucket thật,
đọc trạng thái trong DynamoDB và kiểm tra không có execution Step Functions; xong thì xóa object và bản ghi.

| File | Kết quả | Thời gian tới REJECTED (đo theo chu kỳ đọc 3 giây) |
|---|---|---|
| unsupported.exe | UNSUPPORTED_EXTENSION | 4.3 s |
| empty.pdf | FILE_EMPTY | 4.3 s |
| fake.jpg (chữ thường, đuôi .jpg) | CONTENT_MISMATCH | 4.3 s |
| mismatch.pdf (byte PNG) | CONTENT_MISMATCH | 4.2 s |
| oversize.pdf (> 10 MiB) | FILE_TOO_LARGE | 4.1 s |
| corrupt.pdf | PDF_CORRUPT | 9.1 s |
| encrypted.pdf (RC4-128) | PDF_ENCRYPTED | 8.1 s |
| declared.pdf (PDF thật, khai image/png) | CONTENT_TYPE_MISMATCH | 4.0 s |

8/8 đạt, không ca nào tạo execution. Sau lượt chạy: `validate-failures`, `ingestion-dlq` và `processing-queue`
đều 0 message; log validate trong 15 phút không có ERROR, Traceback hay timeout. Bộ nhớ dùng tối đa 147–148 MB ở
hai lượt gọi, 97 MB ở sáu lượt còn lại. Hai lượt cao khớp với số ca có nạp pypdf (corrupt, encrypted), chưa đối chiếu
từng request. Mức 128 MB cũ thấp hơn số đo này.

### Sự kiện trùng, retry và DLQ

Chạy `scripts/tv2_live_resilience.py` (commit `b525693`) trên cùng stack, trưa 19/12/2026. Ba ca không gọi Textract hay
VietOCR. Code Starter đang deploy giống `lambdas/workflow-starter/app.py` trong repo.

| Ca | Kết quả trên AWS |
|---|---|
| S3 event trùng: upload cùng một PDF hỏng hai lần vào cùng key | Lần đầu `document_rejected`, lần hai log `duplicate_event`. Bản ghi không đổi, không có execution. |
| SQS message trùng: gửi lại hai message của một tài liệu đã xử lý xong | Starter log `outcome=DUPLICATE` cả hai lần. Bản ghi, `startDate` và trạng thái execution không đổi. |
| Message lỗi: tài liệu không có bản ghi | Starter báo `NotReadyError` 3 lần, cách nhau 180 giây, rồi message vào DLQ với body nguyên vẹn. Không có execution. |

Sau lượt chạy cả ba hàng đợi đều trống; dữ liệu thử đã xóa.

Hai điểm khác giữa stack đang chạy và nhánh này:

- `maxReceiveCount` đang deploy là 3 (giá trị trong `main`), nhánh này đặt 5. Cần `terraform apply` để đổi.
- Topic cảnh báo `devops-cloudwatch-alerts` chưa có người đăng ký nên alarm không gửi tới ai. Nhánh này có biến
  `alert_email` để tạo đăng ký.

Chưa chạy trên AWS: file hợp lệ đi tiếp vào OCR (tốn phí), redrive từ DLQ, gọi Validate đồng thời. Redrive và gọi đồng
thời có test Moto trong `tests/integration/test_ingestion_resilience.py`; test này dùng state machine chỉ có state
`Pass` nên chỉ chứng minh tới bước khởi động workflow.

## Trạng thái từng bước

| Bước trong hướng dẫn | Đã triển khai / bằng chứng | Phần còn cần |
| --- | --- | --- |
| Giai đoạn 0 — contract | [CONTRACT.md](CONTRACT.md), người phụ trách TV2 chọn phương án | TV1/TV4/TV5 xác nhận liên thông, quyền lab, region và chính sách ghi đè |
| 0 — môi trường | `.venv` và `requirements-dev.txt` ở gốc repo. Mục lịch sử ghi nhận profile và định danh STS của phiên lab cũ. | Xác minh profile, tài khoản và region của lab mới. |
| 1 — cấu trúc/dependency | Mã Lambda, test, fixture và script đã có trong `main`. | TV5 chạy lại kiểm tra trong môi trường của mình. |
| 2 — config/log/S3 event/key | `config.py`, `observability.py`, `s3_event.py`; decode Unicode/+, kiểm tra key/control char | Trigger S3 thật |
| 3 — quy tắc file | PDF/JPG/JPEG/PNG, magic bytes, rỗng, giới hạn, document_type, mã reject; test boundary | Nhóm xác nhận max trang/không hỗ trợ TIFF; TV3 chịu xử lý file hỏng sâu |
| 4 — message/DynamoDB | `messages.py`, `repository.py`, sample JSON; GetItem consistent, update status có điều kiện | Sample SQS lấy từ AWS; TV1 tạo record trước upload |
| 5 — Validate | Metadata/ETag/IfMatch, kiểm tra record, REJECTED không enqueue, SQS trước QUEUED, duplicate an toàn | IAM thật, S3 object bất biến hoặc phương án versionId |
| 6 — unit test | Bộ test gốc và nhánh lỗi đã chạy trong repo | Chạy lại trong CI/3.12 nếu nhóm dùng runtime chính xác |
| 7 — Workflow Starter | Schema/record/status, pending retry, tên/input xác định, xác minh AlreadyExists, partial batch | State machine Standard thật; quyền StartExecution/DescribeExecution |
| 8 — yêu cầu TV5/Terraform | Stack chung `infra/` có output `tv2_config`. Stack kiểm thử riêng `infra/tv2-dev` dùng module TV2 và workflow giả. | Cần tài khoản hoặc lab đủ quyền để triển khai stack chung và chạy preflight. |
| 9 — kết nối AWS | Identity và probe chỉ đọc đã chạy trên account/region thật; [runbook](README.md), preflight/smoke scripts sẵn sàng | Cloud Foundations Sandbox hiện tại không đủ quyền để dựng hạ tầng; chưa thể chạy preflight/smoke thật |
| 10 — retry/DLQ/redrive | Stack chung đặt visibility timeout 180 giây, `maxReceiveCount=5` theo yêu cầu preflight và DLQ giữ message 14 ngày. Validate gửi message với `QUEUE_DELAY_SECONDS=2`. | Fault injection, message về DLQ, redrive phục hồi trên AWS thật |
| 11 — test matrix | Unit test và Moto integration kiểm tra file hợp lệ, từ chối file, event lặp, lỗi SDK, partial batch và log không chứa PII. | AWS PDF/JPG/PNG, upload gần đồng thời, p95, quota/chi phí, lỗi hạ tầng và event lặp thật |
| 12 — log/metric/alarm | Stack chung quản lý log group theo mẫu `/<project>/<env>/lambda/<name>`. `log_retention_days` mặc định 7 ngày. Alarm Starter theo dõi lỗi Lambda và `StarterRecordFailed`. | Alarm transitions, SNS topic/subscription/nhận thông báo, dashboard/chi phí với TV5 |
| 13 — bàn giao/PR/PROGRESS | Contract, fixture, runbook và mô tả PR đã có trong `main`. | TV1/TV4/TV5 xác nhận contract và thu message, input, log từ AWS. |
| Phụ lục — lỗi/vấn đáp/giới hạn | Các lỗi thường gặp trong guide + runbook; mô tả race, quota, retention, retry và giới hạn chữ ký | Không suy ra production-ready/exactly-once vĩnh viễn từ test local |

## Test matrix còn phải kiểm chứng trên AWS

- [ ] Academy session, account/region và role permissions/trust được xác minh.
- [ ] S3 notification tự gọi Validate và event source mapping tự tiêu thụ SQS.
- [ ] PDF, JPG/JPEG, PNG cho cả INVOICE/TRANSCRIPT → một Standard execution.
- [x] Sai đuôi, 0 byte, >10 MiB, sai magic bytes, PDF hỏng/có mật khẩu, khai sai Content-Type → REJECTED đúng reason
  và không execution (19/12/2026, bảng ở trên).
- [ ] Unicode/khoảng trắng/dấu + trong key; event S3/SQS lặp và gọi gần đồng thời.
- [ ] Race SQS trước QUEUED, message lỗi trong batch chỉ retry chính nó.
- [ ] Validate thiếu record/IAM/object lỗi → validate-failures đúng envelope.
- [ ] Starter lỗi schema/IAM/quota → Processing DLQ sau nhiều lần nhận.
- [ ] Sửa lỗi + redrive đúng hàng, chứng minh không OCR trùng.
- [ ] Queue backlog/DLQ/custom/Lambda/workflow alarm và nhận SNS thông báo.
- [ ] 10–20 upload gần đồng thời: không mất tài liệu, ghi p95 và chi phí.
- [ ] API/presigned URL TV1, quyền user A/B, URL hết hạn và workflow thật TV4/TV3.
- [ ] Lưu bằng chứng đã ẩn danh, TV4 xác nhận input và cập nhật checklist hoàn tất.

Các ô `[ ]` ở đây là việc chưa có bằng chứng AWS, không phải nội dung bị bỏ qua.
PROGRESS định nghĩa `[x]` là đã test và merge; các ô tổng của dự án được giữ nguyên.

## Sửa mẫu hướng dẫn khi đưa vào mã thật

- Pin SDK và dependency runtime thay vì để requirements rỗng; hai ZIP độc lập cho Python3.12/Linux.
- Chặn event bucket sai (nếu set UPLOAD_BUCKET), ID/filename có control char, message MIME sai;
  không ghi reject_detail/file key/tên file vào log; che thông điệp SDK trong traceback Lambda.
- Xác minh mock-plan hạ tầng thay vì coi đoạn Terraform minh họa là deploy được ngay.
- Preflight yêu cầu notification chỉ có prefix `uploads/`, không có suffix; xác minh PK/SK kiểu String.
- Native alarm lỗi và hàng lỗi dùng 1/2 kỳ để bắt lỗi đơn lẻ; alarm backlog giữ 2/2 kỳ.
- `WorkflowStarted` là số StartExecution được chấp nhận, có thể gồm idempotent retry đang chạy;
  muốn đếm workflow mới phải dùng native ExecutionsStarted/lịch sử execution.
- Starter lấy đuôi từ dấu chấm cuối giống Validate, tránh kẹt QUEUED với tên `.pdf`/`.jpg`/`.png`.
- Smoke đối chiếu đủ 11 trường theo tên/kiểu/giá trị, lấy ETag từ PutObject và báo tên trường sai;
  `scope=tv2_ingestion`, `ocr_verified=false` phân biệt tiếp nhận thành công với kết quả OCR.
- Probe dùng paginator và cấu trúc Effect/Action/Principal; trường hợp Condition/Deny/phức tạp
  được chuyển sang danh sách cần TV5 kiểm tra, không tự suy ra quyền IAM hiệu lực.

Trong lần cleanup trước, bucket rỗng tạo dang dở đã được xóa và Terraform state trở lại trống;
đây không phải xác nhận lại tài nguyên AWS hiện tại.

## Sửa tiếp sau rà soát sâu ngày 08/11

- SQS JSON escape U+FFFE/U+FFFF mà không đổi key sau decode; test thêm bộ kiểm tra ký tự
  theo ràng buộc AWS vì Moto chưa thực thi ràng buộc đó.
- Xác minh execution cũ bằng JSON chuẩn hóa có phân biệt kiểu; không ACK input `attempt=true/1.0`
  khi message hiện tại có `attempt=1`, vẫn chấp nhận khác whitespace/thứ tự trường.
- IAM StartExecution dùng ARN workflow gốc, thêm qualifier condition cho alias/version;
  test riêng ARN không qualifier, alias và version bằng mock plan.
- Preflight tính cả batch window, yêu cầu mọi mapping liên quan đang bật có partial batch.
- Smoke quan sát hết cửa sổ sau upload và có vòng quét cuối bắt đầu tại/sau deadline;
  giữ lỗi đã quan sát, ghi thời lượng thực tế, không khẳng định không có execution vĩnh viễn.
- Stack kiểm thử TV2 yêu cầu Terraform từ 1.11 cho test plan-time override. Helper cài bản 1.13.5.
- Đồng bộ ba fixture cùng một object Unicode; bảng bàn giao ghi đúng commit/push đã có.

Các khoảng trống vẫn để chờ: chạy runtime Python 3.12, worker thực sự đồng thời, Lambda hết timeout,
vòng đời retry/DLQ/redrive và tích hợp/persistence của TV4. Không tính các mục này là đã đạt từ test local.

## Số liệu mẫu và số liệu chưa có

| Nội dung | Nguồn và giới hạn sử dụng |
| --- | --- |
| `tests/fixtures/*.json`: size 52341, ETag, ID, bucket, timestamp | Dữ liệu tự dựng để kiểm tra schema, không phải event/message/execution AWS đã thu |
| `tests/helpers.py`, các response trong test Python và Terraform mock | Byte/định danh/trạng thái tự dựng; không chứng minh đọc được tài liệu, IAM hay Textract thật |
| Tiền/số lượng trong `docs/data-model.md` | Ví dụ schema, không phải số liệu hóa đơn hoặc kết quả OCR đã xác minh |
| Kết quả test local | Số liệu đã xác minh được ghi trong PROGRESS hoặc PR liên quan. |
| SHA256/kích thước hai ZIP | Tính từ artifact build; xem `build/tv2/manifest.json`, không tự điền giá trị minh họa |
| 10 MiB, visibility 180s, concurrency 5, ngưỡng alarm | Tham số cấu hình đề xuất, chưa phải kết quả đo hiệu năng |
| p95 AWS, chi phí, độ chính xác OCR, thông lượng AWS | **CHƯA ĐO**; chưa điền số 0 hoặc số ước lượng thành kết quả |
| Message/input/log bàn giao từ AWS thật | **CHƯA THU**; fixture chỉ là mẫu cho các thành viên phát triển song song |

## Phụ thuộc liên thành viên còn chờ

| Thành viên | Phần để chờ xác nhận/cung cấp, TV2 không tự điền thay |
| --- | --- |
| TV1 | API/presigned URL thật, tạo UPLOAD_PENDING trước upload, xác thực user/key và UI map reject_reason; chính sách không ghi đè key |
| TV3 | Mẫu PDF/JPG/PNG đã ẩn danh thực sự đọc được, giới hạn số trang, Textract/parser và kết quả OCR thật |
| TV4 | Xác nhận PK/SK/GSI, Standard workflow ARN thật, nhận đủ 11 trường, conditional QUEUED → PROCESSING và trạng thái/kết quả tiếp theo; JobCallbacks/reprocess nếu cần |
| TV5 | Môi trường/quyền phù hợp, ghép Terraform module, IAM/notification/SQS mapping, CI/CD, SNS/alarm và bằng chứng vận hành thật |

Giữ `docs/tv2/aws-dev.example.json` trống ở các định danh chưa được cung cấp.
Checklist AWS và PROGRESS còn chờ bằng chứng kiểm thử trên AWS.
