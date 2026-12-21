# THEO DÕI TIẾN ĐỘ ĐỒ ÁN

> Cập nhật lần đầu: 06/11/2026
> Tài liệu chi tiết gồm [kế hoạch tổng thể](docs/ke-hoach-tong-the.md) và [README.md](README.md).

File này là bảng tiến độ chung của nhóm. Mỗi Pull Request hoàn thành một công việc phải cập nhật checklist tương ứng.

---

## 1. Quy tắc cập nhật

- `[ ]`: chưa hoàn thành.
- `[x]`: đã hoàn thành, đã test và đã merge vào `main`.
- Mỗi thành viên chịu trách nhiệm cập nhật task của mình trong cùng PR.
- Nếu một task tạo `README`, contract, runbook hoặc fixture mà thành viên
  khác bắt buộc phải dùng, người bàn giao phải ghi vào `PROGRESS.md`:
  người nhận, đường dẫn file, mục đích cần đọc và ô xác nhận.
- Trước khi làm phần tích hợp, thành viên và trợ lý code phải bắt
  đầu từ `PROGRESS.md`, sau đó đọc các file được gắn cho mình trong
  checklist bàn giao; không chỉ tìm `README.md` theo phỏng đoán.

---

## 2. Thông tin thành viên

| Mã | Họ tên/GitHub | Vai trò             | Trạng thái hiện tại |
| --- | --------------- | -------------------- | ----------------------- |
| TV1 | Chưa điền    | Frontend & Auth      | Mã đã merge vào `main` qua PR #4 và #5, chưa kiểm thử trên AWS. |
| TV2 | Chưa điền    | Ingestion & Queue    | Mã đã merge vào `main` qua các commit `19eef25` và `4948c24`, chưa kiểm thử trên AWS. |
| TV3 | Chưa điền    | Core OCR / AI        | Mã đã merge vào `main` qua PR #7 và #8, chưa kiểm thử trên AWS. |
| TV4 | Chưa điền    | Data & Orchestration | Mã state machine và Lambda Notification đã merge vào `main`, chưa kiểm thử trên AWS. |
| TV5 | Quân | DevOps & Infra | Đã kiểm chứng `d6a4030` trên AWS dev ngày 21/12. [Nhật ký](docs/tv5/DEV_HISTORY.md) và [đợt tách quyền Lambda](docs/tv5/TV5_HARDENING.md). |

---

## 3. Tổng quan các mốc

- [ ] **M0 — Thống nhất:** Nhóm đã duyệt thứ tự triển khai và phân công.
- [ ] **M1 — Nền móng:** Hạ tầng tối thiểu, giao diện giả, parser khung và thiết kế dữ liệu đã sẵn sàng.
- [ ] **M2 — Tiếp nhận file:** Upload → S3 → Validate → SQS hoạt động.
- [ ] **M3 — Xử lý tài liệu:** Step Functions → Textract → Parser → DynamoDB hoạt động.
- [ ] **M4 — Sản phẩm hoàn chỉnh:** Website upload và xem được kết quả của cả hai loại tài liệu.
- [ ] **M5 — Sẵn sàng demo:** Kiểm thử lỗi, bảo mật, log, chi phí, báo cáo và tổng duyệt hoàn tất.

---

## 4. Giai đoạn 0 — Cả nhóm thống nhất

Phụ trách: Nhóm trưởng điều phối, cả nhóm duyệt.

- [ ] Thống nhất thứ tự các giai đoạn.
- [ ] Thống nhất vai trò của TV1–TV5 theo `README.md`.
- [ ] Chốt phạm vi bắt buộc của bản demo.
- [ ] Chốt loại file, kích thước và số trang tối đa.
- [ ] Chốt cấu trúc dữ liệu chung.
- [ ] Chốt cấu trúc kết quả hóa đơn.
- [ ] Chốt cấu trúc kết quả bảng điểm.
- [ ] Chốt trạng thái: `UPLOAD_PENDING`, `QUEUED`, `PROCESSING`, `SUCCEEDED`, `NEEDS_REVIEW`, `FAILED`, `REJECTED`.
- [ ] Chốt API giữa website và backend.
- [ ] Chốt message mà TV2 bàn giao cho TV4.
- [ ] Chuẩn bị bộ test đã ẩn danh: tối thiểu 10 hóa đơn + 10 bảng điểm.

### Điều kiện để chuyển sang Giai đoạn 1

Không yêu cầu TV1–TV4 phải code xong. Chỉ xác nhận rằng các quy ước đã đủ rõ để mỗi người bắt đầu làm phần của mình mà không hiểu khác nhau.

- [ ] TV1 xác nhận đã hiểu dữ liệu website sẽ gửi và nhận.
- [ ] TV2 xác nhận đã hiểu cấu trúc message bàn giao cho TV4.
- [ ] TV3 xác nhận đã hiểu kết quả mà hai parser phải tạo ra.
- [ ] TV4 xác nhận đã hiểu dữ liệu cần lưu và các trạng thái.
- [ ] TV5 xác nhận đã biết các tài nguyên AWS cần tạo.
- [ ] Cả nhóm duyệt data contract, API contract và message contract.

---

## 5. Giai đoạn 1 — Dựng khung song song

### TV5 — Tạo nền móng AWS

- [ ] Chốt AWS region, tên project, tên môi trường và tags.
- [ ] Tạo Terraform skeleton, variables và outputs.
- [ ] Tạo S3 Upload bucket.
- [ ] Tạo S3 Results bucket.
- [ ] Tạo DynamoDB Documents.
- [ ] Tạo DynamoDB JobCallbacks và TTL.
- [ ] Tạo SQS Processing Queue và DLQ.
- [ ] Tạo SNS Textract Completion Topic.
- [ ] Tạo Lambda skeleton cho các module.
- [ ] Tạo Step Functions skeleton.
- [ ] Tạo CloudWatch log groups.
- [ ] Kiểm tra `terraform fmt`, `validate`, `plan`.
- [ ] Deploy thành công môi trường `dev` tối thiểu.

### TV1 — Làm giao diện bằng dữ liệu giả

> Cập nhật 09/11/2026 — [PR #5](https://github.com/quanpt090706/idp-aws-pipeline/pull/5)
> đã đưa lên nhánh `feature/tv1-frontend`: giao diện login → upload → processing
> → invoice/transcript result, chế độ mock dùng fixture có sẵn và chế độ
> Cognito/API thật. `npm test` đạt 7 test, build mock/live thành công, smoke
> test trên Edge đi hết hai loại tài liệu và CI frontend đạt. Chưa chạy luồng
> end-to-end trên AWS; frontend phụ thuộc API/IaC ở PR #4. Giữ các ô `[ ]` theo
> quy tắc ở mục 1 cho tới khi PR được review và merge.

- [ ] Vẽ luồng login → upload → processing → result.
- [ ] Tạo frontend skeleton và lệnh build.
- [ ] Làm trang đăng nhập giả.
- [ ] Làm trang upload hóa đơn/bảng điểm.
- [ ] Làm trạng thái loading, empty và error.
- [ ] Làm trang kết quả hóa đơn bằng mock JSON.
- [ ] Làm trang kết quả bảng điểm bằng mock JSON.
- [ ] Frontend build thành công.

### TV2 — Viết phần kiểm tra file

> Triển khai local và bằng chứng kiểm thử: [TV2 — trạng thái Bước 0–13](docs/tv2/IMPLEMENTATION_STATUS.md).
> Giữ các ô `[ ]` cho đến khi đạt tiêu chí test + merge theo quy tắc ở mục 1.

- [ ] Viết quy tắc chấp nhận/từ chối file.
- [ ] Tạo S3 event mẫu.
- [ ] Viết hàm đọc và URL-decode S3 key.
- [ ] Viết hàm kiểm tra loại file.
- [ ] Viết hàm kiểm tra kích thước.
- [ ] Viết hàm tạo SQS message theo contract.
- [ ] Viết unit test cho file hợp lệ và không hợp lệ.

### TV3 — Viết parser bằng dữ liệu mẫu

> Cập nhật local 09/11/2026 trên nhánh `khoa/tv3`: 9 hạng mục
> code/fixture đã hoàn thành và 6 unit test chạy thành công; còn bàn
> giao kết quả cho TV4.

- [x] Chuẩn bị raw Textract JSON mẫu cho hóa đơn.
- [x] Chuẩn bị raw Textract JSON mẫu cho bảng điểm.
- [x] Viết parser hóa đơn khung.
- [x] Trích xuất vendor, date và total.
- [x] Trích xuất danh sách sản phẩm.
- [x] Viết parser bảng điểm khung.
- [x] Trích xuất thông tin sinh viên.
- [x] Trích xuất danh sách môn học.
- [x] Viết unit test cho trường hợp thiếu dữ liệu.
- [ ] Bàn giao cho TV4: PR/nhánh code, hai JSON kết quả mẫu trong
  `tests/fixtures/expected/`, hai JSON Schema trong `lambdas/parse/schemas/`,
  cấu trúc output `document_type`/`confidence`/`warnings`/`extracted`, lệnh chạy
  test và kết quả 6 test thành công; TV4 xác nhận dùng được các mẫu này
  để thiết kế Step Functions và lưu dữ liệu vào DynamoDB.
- [ ] TV4 đọc `lambdas/parse/README.md` (mục **Output contract tạm thời**),
  `tests/fixtures/expected/invoice.json` và
  `tests/fixtures/expected/transcript.json`; xác nhận tên field phù hợp với
  state machine và DynamoDB trước khi tích hợp.

### TV4 — Thiết kế dữ liệu và quy trình

- [ ] Liệt kê các cách hệ thống cần đọc/ghi dữ liệu.
- [ ] Chốt DynamoDB key và GSI.
- [ ] Chốt JobCallbacks schema và TTL.
- [ ] Chốt quy tắc chuyển trạng thái.
- [ ] Vẽ quy trình Step Functions.
- [ ] Thiết kế happy path.
- [ ] Thiết kế retry, timeout và failure path.
- [ ] Tạo state machine bằng các Lambda giả.

### Điều kiện để chuyển sang Giai đoạn 2

- [ ] TV5 đã bàn giao hạ tầng `dev` tối thiểu.
- [ ] TV1 hiển thị được mock invoice và transcript.
- [ ] TV2 có validation skeleton và unit test cơ bản.
- [ ] TV3 có hai parser skeleton chạy được trên fixture.
- [ ] TV4 có state machine skeleton chạy được với kết quả giả.

---

## 6. Giai đoạn 2 — TV2 kết nối luồng tiếp nhận file

Phụ trách chính: TV2. Hỗ trợ hạ tầng: TV5. Nhận bàn giao: TV4.

- [ ] Kết nối S3 ObjectCreated với Lambda Validate.
- [ ] Lambda Validate đọc được metadata của file.
- [ ] File hợp lệ được cập nhật `QUEUED`.
- [ ] File không hợp lệ được cập nhật `REJECTED` và có lý do.
- [ ] File hợp lệ được gửi vào SQS.
- [ ] Cấu hình SQS visibility timeout và retry.
- [ ] Cấu hình DLQ và redrive policy.
- [ ] Viết Lambda Workflow Starter nhận message từ SQS.
- [ ] Workflow Starter gọi được Step Functions.
- [ ] Hai event trùng nhau không tạo hai quy trình xử lý.
- [ ] Test file PDF/JPG/PNG hợp lệ.
- [ ] Test file sai loại, quá lớn và event bị lặp.

Bàn giao cho TV4:

- [ ] Có sample SQS message thật.
- [ ] Có input mà Step Functions nhận được.
- [ ] Có PR, cách test và bằng chứng log.

### Điều kiện để chuyển sang Giai đoạn 3

- [ ] File hợp lệ đi hết luồng sau:

```text
Upload file → S3 → Validate → SQS → Workflow Starter
```

- [ ] File không hợp lệ bị `REJECTED` và không đi vào Textract.
- [ ] TV4 xác nhận đã nhận được input đúng contract từ TV2.

---

## 7. Giai đoạn 3 — TV4 tạo luồng điều phối

Phụ trách chính: TV4. Hỗ trợ: TV3 và TV5.

- [ ] Hiện thực Step Functions từ sơ đồ đã duyệt.
- [ ] Nhận đúng input từ Workflow Starter.
- [ ] Ghi trạng thái `PROCESSING`.
- [ ] Phân nhánh đúng `INVOICE` và `TRANSCRIPT`.
- [ ] Dùng callback token để chờ Textract.
- [ ] Cấu hình retry cho lỗi tạm thời.
- [ ] Cấu hình timeout cho bước chờ.
- [ ] Cấu hình Catch và ghi `FAILED`.
- [ ] Tạo persistence adapter cập nhật DynamoDB.
- [ ] Kiểm tra state machine bằng Lambda/kết quả giả.

### Điều kiện để chuyển sang Giai đoạn 4

- [ ] Luồng giả lập sau chạy được:

```text
SQS message → Step Functions → PROCESSING
→ kết quả giả → SUCCEEDED/FAILED
```

- [ ] Retry, timeout và Catch path đã được test bằng lỗi giả.
- [ ] TV3 nhận được input và callback contract cần cho Textract.

---

## 8. Giai đoạn 4 — TV3 kết nối Textract và parser

Phụ trách chính: TV3. Hỗ trợ callback/data: TV4. Hỗ trợ quyền: TV5.

> Cập nhật local 09/11/2026 trên nhánh `khoa/tv3`: hai handler Giai đoạn 4
> đã được hiện thực và có 16 unit test handler chạy thành công.
> Các ô code/test local được đánh dấu để bàn giao trên nhánh; ba ô cần
> AWS thật vẫn giữ `[ ]` đến khi xác minh trên môi trường `dev`.
>
> Cập nhật local 10/11/2026: đã bổ sung wiring root Terraform cho biến môi
> trường TV3, SNS → Parse Lambda, role Step Functions/Textract, TTL bảng
> JobCallbacks và Lambda Notification; thêm công cụ smoke test AWS có chốt
> `--confirm-dev-write`. Kết quả local: 309 Python tests + 5 subtests và 7
> frontend tests pass, `terraform validate` thành công. Chưa chạy smoke AWS vì
> máy hiện không có credentials/profile; ba ô AWS thật bên dưới vẫn để `[ ]`.
>
> Cập nhật local 19/12/2026: parser hóa đơn ưu tiên tổng hóa đơn khi Textract
> trả cả tổng và số dư còn phải trả. Parser bảng điểm ưu tiên điểm tổng kết,
> đọc điểm có thang và bỏ dòng tổng hợp khỏi danh sách môn. Đã thêm ca hồi
> quy từ fixture tổng hợp. Cần đối chiếu với tài liệu thật trên dev.
>
> Rà soát theo góp ý TV2: bổ sung kiểm thử hồi quy cho dữ liệu MST/địa chỉ
> bị nhầm thành bên bán, nhãn hóa đơn song ngữ, số hóa đơn cạnh ký hiệu
> và dòng chữ ký cuối trang. Khoanh riêng ca `TOTAL_MISMATCH` tổng hợp của
> `ENV10` với kết quả trên JSON OCR thật.

> Cập nhật local 20/12/2026: thêm `npm --prefix frontend run dev:ocr` và
> công cụ replay theo SHA-256, lập dự toán Textract, đo pha và đối chiếu từng
> tệp. Đã thử PDF có chữ và VietOCR trên Python 3.12 đã ghim. Tiếp tục hoàn
> thiện bộ mẫu và đo trực tiếp AWS dev theo [hướng dẫn bàn giao](docs/local-ocr.md).

> Bổ sung OCR có kiểm chứng local. Đã chạy A/B đủ 105 tài liệu trong
> `web_corpus` và lưu CSV cùng bằng chứng theo vùng. Giữ chế độ cảnh báo
> khi đọc lại vì chưa thấy cải thiện độ chính xác trên tập giữ riêng.
> [Hướng dẫn và báo cáo](docs/local-ocr.md).
>
> Báo cáo local mới nhất: tách vùng bảng điểm tăng số điểm đúng trên tập
> `web_corpus` từ 136/209 lên 142/209. Trên 48 ảnh hóa đơn tiếng Việt của bộ
> bàn giao, bước tự nhận diện mới tăng từ 52/240 lên 183/240 trường đúng
> khi đọc lại tệp gốc. Các thay đổi này hiện chạy trong backend local.

### Tài liệu TV3 phải bàn giao cho người phối hợp

- [ ] **TV4** đọc `lambdas/parse/README.md`, `docs/tv4/CONTRACT.md` và hai
  handler `lambdas/start-job/handler.py`, `lambdas/parse/handler.py`; xác nhận
  payload callback gồm `status`, `s3_result_key`, `confidence`, `extracted`,
  `warnings` dùng được trong Step Functions.
- [ ] **TV5** đọc `lambdas/parse/README.md`, mục
  **Cấu hình AWS cần được TV5 cung cấp**, và
  `docs/tv4/CONTRACT.md`, mục **Giao diện bảng phụ JobCallbacks**; xác nhận
  đã cấu hình biến môi trường, IAM, SNS subscription, S3 Results và
  bảng JobCallbacks cho hai Lambda TV3.
- [ ] **TV4 và TV5** phản hồi ngay trong PR TV3 hoặc nhóm chat rằng đã
  đọc các file trên; nếu contract hoặc tên biến không khớp thì chốt
  một tên chung trước khi deploy.

- [ ] Chạy thử `StartExpenseAnalysis` với một hóa đơn.
- [ ] Chạy thử `StartDocumentAnalysis` với một bảng điểm.
- [x] Viết Lambda Start Textract Job.
- [x] Lưu `job_id`, `document_id`, callback token và TTL.
- [ ] Textract gửi thông báo hoàn thành qua SNS.
- [x] Viết Lambda nhận SNS callback.
- [x] Lấy đủ các trang kết quả Textract.
- [x] Lưu raw JSON vào S3 Results.
- [x] Không truyền raw JSON lớn qua Step Functions/DynamoDB.
- [x] Hoàn thiện parser hóa đơn.
- [x] Hoàn thiện parser bảng điểm.
- [x] Tính confidence và warnings.
- [x] Gắn `NEEDS_REVIEW` khi thiếu trường hoặc confidence thấp.
- [x] Callback thành công làm Step Functions tiếp tục.
- [x] Callback thất bại làm Step Functions đi vào nhánh lỗi.

Bàn giao cho TV4:

- [ ] Raw-result S3 key.
- [ ] Normalized JSON đúng data contract.
- [ ] Warnings, confidence và trạng thái đề xuất.
- [ ] Unit-test report và accuracy report ban đầu.

---

## 9. Giai đoạn 5 — TV4 lưu kết quả thật

Phụ trách chính: TV4. Bàn giao kết quả cho TV1.

- [ ] Tích hợp Lambda/parser thật của TV3 vào Step Functions.
- [ ] Lưu raw-result pointer.
- [ ] Lưu normalized invoice result.
- [ ] Lưu normalized transcript result.
- [ ] Cập nhật `SUCCEEDED` khi kết quả đạt yêu cầu.
- [ ] Cập nhật `NEEDS_REVIEW` khi thiếu/không chắc chắn.
- [ ] Cập nhật `FAILED` khi có lỗi kỹ thuật.
- [ ] Ngăn trạng thái cuối bị ghi đè sai.
- [ ] Test callback bị gửi hai lần.
- [ ] Test parser lỗi và database update lỗi.

Bàn giao cho TV1:

- [ ] Có document API response thật cho invoice.
- [ ] Có document API response thật cho transcript.
- [ ] Có response cho `NEEDS_REVIEW`, `FAILED` và `REJECTED`.

---

## 10. Giai đoạn 6 — TV1 kết nối website thật

Phụ trách chính: TV1. Hỗ trợ hạ tầng: TV5. Hỗ trợ dữ liệu: TV4.

> Cập nhật 09/11/2026 — [PR #4](https://github.com/quanpt090706/idp-aws-pipeline/pull/4)
> đã đưa lên nhánh `feature/tv1-document-api`: Cognito, API Gateway JWT,
> Lambda tạo bản ghi `UPLOAD_PENDING` và presigned URL, API danh sách/chi tiết
> theo `user_id`, Terraform frontend bucket private/CloudFront/CORS. Đã chạy
> 284 test Python, `terraform validate` và CI thành công. Chưa apply hoặc smoke
> test trên AWS vì môi trường hiện tại chưa có credentials; cần xác nhận tích hợp
> TV2/TV4. Các ô bên dưới vẫn `[ ]` theo quy tắc ở mục 1 vì PR chưa merge.

- [ ] Tích hợp Cognito login/logout.
- [ ] API từ chối request không có token hợp lệ.
- [ ] Viết API tạo document và presigned upload URL.
- [ ] Website upload trực tiếp lên S3.
- [ ] Viết API danh sách document có pagination.
- [ ] Viết API xem chi tiết document.
- [ ] User chỉ xem được document của mình.
- [ ] Website hiển thị danh sách và trạng thái.
- [ ] Polling dừng khi document có trạng thái cuối.
- [ ] Hiển thị invoice result thật.
- [ ] Hiển thị transcript result thật.
- [ ] Hiển thị warnings và confidence.
- [ ] Hiển thị thông báo lỗi dễ hiểu.
- [ ] Deploy frontend qua CloudFront.
- [ ] Frontend bucket không public.
- [ ] CORS chỉ cho phép origin cần thiết.

### Điều kiện để chuyển sang Giai đoạn 7

- [ ] Luồng người dùng sau chạy được:

```text
Đăng nhập → Upload → Processing → Xem kết quả
```

- [ ] Luồng trên hoạt động cho hóa đơn.
- [ ] Luồng trên hoạt động cho bảng điểm.
- [ ] TV5 nhận bàn giao danh sách log, metric và alarm cần hoàn thiện.

---

## 11. Giai đoạn 7 — TV5 hoàn thiện vận hành

Phụ trách chính: TV5. Các thành viên cung cấp test/log cho module của mình.

Lịch sử tích hợp và kiểm tra từ 19 đến 21/12/2026 nằm trong [nhật ký triển khai dev](docs/tv5/DEV_HISTORY.md).

- [x] Cấp [quyền đọc AWS dev cho TV3 và TV4](docs/tv5/TEAM_ACCESS.md) và chuẩn bị mẫu giả lập.
- [ ] TV3 và TV4 xác nhận đăng nhập MFA và đọc được mẫu.

- [ ] TV4 xác nhận kết quả nghiệm thu workflow và email theo [hợp đồng TV4](docs/tv4/CONTRACT.md).

- [ ] Tách IAM role theo từng Lambda/dịch vụ. Đã triển khai dev và đạt [12 ca IAM](docs/tv5/verification/iam-dev.csv), chờ merge.
- [ ] TV1 và TV3 xác nhận [quy ước giảm giá](docs/tv5/TV5_HARDENING.md#giảm-giá-trên-hóa-đơn) và kiểm thử qua giao diện.
- [ ] TV1 xác nhận [quyền đọc cấu hình và kiểm thử A/B](docs/tv5/TV1_ACCESS.md).
- [ ] Không sử dụng quyền rộng không cần thiết.
- [ ] S3 Upload, Results và Frontend đúng chính sách public/private.
- [ ] Bật mã hóa lưu trữ.
- [x] Cấu hình log retention.
- [ ] Log có `document_id` và `request_id`.
- [ ] Log không chứa token, presigned URL, task token hoặc PII.
- [x] Tạo CloudWatch Dashboard. Xem [báo cáo đo tải, phục hồi và chi phí ngày 20/12](docs/tv5/LOAD_REPORT.md).
- [x] Triển khai PR #12–13, đối chứng ngày và kiểm tra 20 trang Textract thật. [Kết quả 21/12](docs/tv5/VERIFICATION_21-12.md).
- [x] Tạo alarm cho Lambda errors.
- [x] Tạo alarm cho SQS message chờ quá lâu.
- [x] Tạo alarm khi DLQ có message.
- [ ] Tạo alarm khi Step Functions thất bại/timeout.
- [ ] Cấu hình X-Ray nếu thuộc phạm vi đã chốt.
- [ ] Tạo CI chạy lint, unit test, build và Terraform checks.
- [ ] Cấu hình deploy bằng GitHub OIDC, không dùng AWS key dài hạn.
- [x] Tạo AWS Budget `idp-monthly` 10 USD/tháng và 3 cảnh báo chi phí trên AWS Console.
- [ ] Kích hoạt người nhận Budget. Đã kiểm tra ngày 21/12, cả 5 địa chỉ vẫn là `inactive`.
- [ ] Tạo S3 lifecycle cho dữ liệu demo. Đã triển khai và đọc lại hai cấu hình trên dev, chờ merge.
- [ ] Viết hướng dẫn deploy, rollback và destroy.

---

## 12. Giai đoạn 8 — Cả nhóm kiểm thử và demo

> Kiểm thử local ngày 18/12/2026 trên nhánh `thach/system-hardening` (Windows,
> Python 3.12): `pytest` 405 passed và 23 subtests, frontend 12 tests passed,
> `terraform test` ở `infra/` 6 passed và ở `infra/tv2-dev/` 5 passed,
> `terraform fmt -check` và `validate` sạch. Đây chỉ là kiểm thử local với moto
> và mock provider; các ô dưới đây vẫn để `[ ]` cho tới khi chạy trên AWS thật.

### Luồng chính

- [ ] Hóa đơn rõ → `SUCCEEDED` và hiển thị đúng.
- [ ] Hóa đơn mờ/thiếu field → `NEEDS_REVIEW`.
- [ ] Bảng điểm một trang → hiển thị đúng sinh viên và môn.
- [ ] Bảng điểm nhiều trang → không mất trang/header lặp.

### Luồng lỗi

- [ ] File sai định dạng → `REJECTED`, không gọi Textract.
- [ ] File vượt giới hạn → bị chặn và có lý do.
- [ ] S3/SQS event gửi lặp → không OCR hai lần.
- [ ] Textract lỗi → retry/Catch → `FAILED`.
- [ ] Message lỗi nhiều lần → DLQ.
- [ ] Callback timeout → state machine kết thúc có kiểm soát và alarm.

### Bảo mật

- [ ] User B không xem được document User A.
- [ ] API không token bị từ chối.
- [ ] Presigned URL hết hạn không còn sử dụng được.
- [ ] Không bucket nhạy cảm nào public.
- [ ] Repo không chứa secret, tfstate, tfvars thật hoặc PII.

### Hiệu năng và đo lường

- [ ] Test 10–20 file được upload gần đồng thời.
- [ ] Ghi tỷ lệ `SUCCEEDED`, `NEEDS_REVIEW`, `FAILED`.
- [ ] Ghi thời gian xử lý trung bình và p95.
- [ ] Ghi accuracy cho các field bắt buộc.
- [ ] Ghi chi phí ước tính/thực tế của bộ test.

### Tài liệu và demo

- [ ] README phản ánh đúng hệ thống thực tế.
- [ ] Sơ đồ kiến trúc khớp với code/Terraform.
- [ ] Có hướng dẫn deploy, test và cleanup.
- [ ] Hoàn thành báo cáo.
- [ ] Hoàn thành slide.
- [ ] Chốt kịch bản demo 8–10 phút.
- [ ] Tổng duyệt demo lần 1.
- [ ] Sửa các lỗi sau lần 1.
- [ ] Tổng duyệt demo lần 2.
- [ ] Quay video demo dự phòng.
- [ ] Chụp bằng chứng S3, SQS, Step Functions, DynamoDB và CloudWatch.
- [ ] Tạo release tag cho bản demo.

---

## 13. Tiến độ theo tuần

### Tuần 1 — Contract và khung ban đầu

- [ ] Giai đoạn 0 hoàn thành.
- [ ] TV5 deploy hạ tầng `dev` tối thiểu.
- [ ] TV1 hiển thị được mock invoice/transcript.
- [ ] TV2 hoàn thành validation skeleton và unit test.
- [ ] TV3 có hai parser skeleton và raw fixtures.
- [ ] TV4 có database/state-machine design và stub flow.

### Tuần 2 — Module chính

- [ ] TV1 đăng nhập và upload được.
- [ ] TV2 hoàn thành S3 → Validate → SQS → Workflow Starter.
- [ ] TV3 hoàn thành Textract callback và hai parser.
- [ ] TV4 hoàn thành state machine, persistence và status.
- [ ] TV5 hoàn thành hạ tầng/IAM cần cho tích hợp.

### Tuần 3 — Tích hợp

- [ ] Invoice chạy end-to-end trên website.
- [ ] Transcript chạy end-to-end trên website.
- [ ] Retry, DLQ, duplicate event và failure path được test.
- [ ] Authorization và ownership được test.
- [ ] Dashboard, alarms và CI hoạt động.

### Tuần 4 — Ổn định và demo

- [ ] Chạy toàn bộ test matrix.
- [ ] Đo accuracy, latency, success rate và chi phí.
- [ ] Fix toàn bộ lỗi blocker/high.
- [ ] Hoàn thành README, báo cáo và slide.
- [ ] Tổng duyệt hai lần và quay video dự phòng.
- [ ] Tạo release tag.

---

## 14. Blocker hiện tại

| Ngày | Thành viên | Task/Giai đoạn | Vấn đề               | Cần ai hỗ trợ | Trạng thái |
| ----- | ------------ | ---------------- | ----------------------- | ---------------- | ------------ |
| 19/12/2026 | Cả nhóm | Nghiệm thu bản mới trên dev | Hạ tầng sẵn sàng. Cần thống nhất thời điểm và chi phí 2 lượt Textract. | TV4, TV5 | Chờ nhóm chốt |

---

## 15. Quyết định/thay đổi cần cả nhóm duyệt

| Ngày      | Đề xuất                                                       | Lý do                         | Ảnh hưởng  | Kết quả   |
| ---------- | ---------------------------------------------------------------- | ------------------------------ | ------------- | ----------- |
| 06/11/2026 | Duyệt thứ tự 8 giai đoạn và phân công theo `README.md` | Thống nhất cách triển khai | Toàn dự án | Đã duyệt |

---

## 16. Xác nhận hoàn thành dự án

- [ ] M0 đến M5 đều hoàn thành.
- [ ] Tất cả task P0 đã merge và test.
- [ ] Không còn blocker hoặc lỗi mức nghiêm trọng.
- [ ] Cả 5 thành viên đã xác nhận phần bàn giao của mình.
- [ ] Nhóm trưởng đã duyệt release dùng để demo.
