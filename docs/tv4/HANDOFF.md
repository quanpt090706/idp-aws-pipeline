# Bàn giao TV4 — Data & Orchestration

## Cập nhật sau báo cáo trưa 19/12/2026

- Theo thông báo đính chính của nhóm và [nhật ký TV5 trên main](https://github.com/quanpt090706/idp-aws-pipeline/blob/main/docs/tv5/DEV_HISTORY.md), code TV1–TV4 đã tích hợp vào `main`, bản mới đã triển khai lên AWS dev và CloudWatch đã có email nhận cảnh báo. Dùng `main` để đối chiếu code. Các ca nghiệm thu thật chờ nhóm chốt người chạy và thời điểm, gồm hai lượt Textract cho một hóa đơn và một bảng điểm tiếng Anh.
- GitHub `main` đã tích hợp tại `138cacd`. Quân đã hoàn tác `47fcba0` ở `25c609f`, merge phần bàn giao ở `f29fa3c` và bổ sung xử lý callback Textract ở `853a4cf`. Lambda Parse đọc lại token và thử gửi qua token thay thế một lần nếu token cũ hết hiệu lực và bản ghi vẫn thuộc cùng tài liệu và lượt xử lý.
- Chạy lại bộ kiểm thử TV4, StartJob và Parse trên bản sao sạch của `138cacd`. **83 test đạt**. Theo nhật ký TV5, bản tích hợp đạt 609 test Python, 25 subtest, 28 test frontend và 13 test Terraform mock. [Nhật ký TV5](https://github.com/quanpt090706/idp-aws-pipeline/blob/138cacd/docs/tv5/DEV_HISTORY.md)
- Đọc lại AWS dev. Cả hai bước Notification đã truyền `execution_id`, và cả hai bước chờ Textract đã có retry `ThrottlingException`. Đây là bằng chứng trực tiếp về cấu hình state machine sau triển khai.
- Kiểm tra lại riêng email trên AWS dev. `handler.py` trong gói Lambda Notification khớp `main` ở `90aafa3`. Hai bước gửi mail đều có `execution_id` và retry `NotificationRetryableError`. SES bật gửi trong sandbox, cả hai địa chỉ đã xác minh, hai alarm Notification đang `OK`. Trong cửa sổ 24 giờ được đọc chưa thấy log SES tiếp nhận, bỏ qua gửi trùng hoặc lỗi gửi email. Bộ test email đạt **28 ca**, gồm ca tái hiện SES đã nhận nhưng DynamoDB không lưu được `MessageId`. Khi đó Lambda trả `SENT`, bản ghi vẫn là `SENDING` và không kích hoạt alarm lỗi gửi. Lượt kiểm tra chỉ đọc cấu hình và log, chưa gửi thư thật.
- Nhật ký TV5 dùng **hóa đơn và bảng điểm tiếng Anh**, mỗi file một trang và đã ẩn danh, cho hai lượt Textract. Đã bổ sung `bang-diem-tieng-anh-mau.pdf` có dữ liệu giả để dùng trong ca nghiệm thu TV5. Kết quả retry, gửi trùng và DLQ trong báo cáo TV2 là bằng chứng ingestion, lưu riêng với ca Step Functions và SES của TV4.

## Phạm vi và phiên bản

Đầu việc TV4 gồm điều phối OCR bằng Step Functions, lưu trạng thái và kết quả, bảo toàn OCR gốc sau khi xác nhận và gửi thông báo SES. Phần rà soát và kiểm thử ứng viên đã đạt. Bản mới đã lên AWS dev. Nghiệm thu luồng thật đang chờ nhóm chốt lịch chạy.

| Mục | Phiên bản đã đối chiếu |
| --- | --- |
| `origin/main` trước tích hợp | `47fcba0`. Nội dung cây Git khớp bản merge PR #11 ở `60d4043`. |
| Nhánh ứng viên | `thach/plan-tv-completion` ở `7544c17`. |
| Thay đổi liên quan TV4 | `d3f04d2` cho Notification và state machine, `fa2c765` cho retry throttling, `db5e6c4` của TV3 cho hợp đồng callback khi retry. |
| Môi trường đọc cấu hình | AWS dev, `ap-southeast-1`. |

## Bằng chứng kiểm tra

| Kiểm tra | Kết quả |
| --- | --- |
| Toàn bộ Python trên bản sao sạch của `7544c17` | **556 test và 25 subtest đạt**. |
| Frontend trên `7544c17` | **27 test đạt**. |
| Kiểm tra bổ sung trong bản sao tạm | **87 test liên quan đạt**. Bao gồm hai lượt Notification chồng nhau chỉ gửi một email, truyền lại callback bằng task token mới và đối chiếu byte của file gốc cùng JSON OCR trên S3 trước/sau xác nhận. |
| Tương thích workflow cũ | Giả lập hai lượt gọi Notification cùng sự kiện thiếu `execution_id` cho kết quả hai lần gửi. Với `execution_id`, hai lượt chồng nhau chỉ có một lần gửi. |
| AWS `ValidateStateMachineDefinition` | `OK`, không có chẩn đoán, với ASL ứng viên đã điền các biến mẫu. |
| AWS `TestState` với lỗi giả lập | **10/10 đạt** theo bảng bên dưới. Lượt đầu của bốn ca Notification bị API từ chối vì context truyền `Task` không phù hợp. Chạy lại với context chỉ có `Execution` thì cả bốn ca đạt. |

Chạy local từ gốc repo trên nhánh ứng viên, với dependency đã khóa trong `requirements-dev.txt`.

```bash
python -m pytest -p no:cacheprovider -q
python -m pytest -q tests/tv4 tests/tv3 tests/tv1/test_document_api.py tests/integration/test_vi_invoice.py
cd frontend
node --experimental-test-isolation=none --test tests/*.test.mjs
```

| State kiểm tra qua `TestState` | Lỗi giả lập và số lượt retry đã dùng | Kết quả |
| --- | --- | --- |
| `WaitForTextractInvoiceAnalysis`, `WaitForTextractTranscriptAnalysis` | `ThrottlingException`, 0 | `RETRIABLE` ở cả hai state. |
| Hai state chờ Textract | `ThrottlingException`, 5 | `CAUGHT_ERROR` → `HandleFailure` ở cả hai state. |
| Hai state chờ Textract | `States.Timeout`, 0 | `CAUGHT_ERROR` → `HandleFailure` ở cả hai state. |
| `SendCompletionNotification`, `SendFailureNotification` | `NotificationRetryableError`, 0 | `RETRIABLE` ở cả hai state. |
| `SendCompletionNotification` | `NotificationRetryableError`, 3 | `CAUGHT_ERROR` → `WorkflowSucceeded`. |
| `SendFailureNotification` | `NotificationRetryableError`, 3 | `CAUGHT_ERROR` → `WorkflowFailed`. |

Dùng toàn bộ ASL đã điền biến, đặt `stateName` theo bảng, truyền lỗi qua `mock.errorOutput` và số lượt đã dùng qua `stateConfiguration.retrierRetryCount`. Đặt `Task.Token` trong context giả lập của hai state chờ callback. Với hai state Notification, đặt `Execution.Id` trong context. Kết quả này xác nhận hành vi điều phối của ASL ứng viên. [AWS TestState](https://docs.aws.amazon.com/step-functions/latest/dg/test-state-isolation.html)

## Trạng thái AWS dev trước khi tích hợp

- `idp-dev-validate` có **256 MB**. Lượt này chỉ kiểm tra cấu hình bộ nhớ, chưa xác minh hash gói Lambda. Kết quả 8/8 file bị từ chối lấy từ [biên bản TV2 trên nhánh ứng viên](https://github.com/quanpt090706/idp-aws-pipeline/blob/7544c17/docs/tv2/IMPLEMENTATION_STATUS.md#kiểm-thử-thật-trên-aws-ngày-19122026). Các ca đó dừng trước Step Functions.
- Workflow `idp-dev-pipeline-orchestrator` đang `ACTIVE` và có `InspectInvoice`. Cả `SendCompletionNotification` lẫn `SendFailureNotification` **chưa truyền `execution_id`**. Cả hai state chờ Textract hóa đơn và bảng điểm đều chưa có retrier mang tên lỗi `ThrottlingException` như ASL ứng viên.
- `idp-dev-notification` đang `Active`, có **256 MB** và đã cấu hình bảng Documents. SES đã bật gửi và còn ở sandbox. Địa chỉ gửi và hộp thư thử đang cấu hình đều đã được SES xác minh. Quyền `GetItem`/`UpdateItem` và phiên bản code Notification đang chạy còn cần kiểm tra khi triển khai và nghiệm thu.
- Các lệnh AWS trong lượt này chỉ đọc cấu hình hoặc chạy mock. Chưa chạy Terraform plan/apply, chưa gửi SES thật và chưa chạy file qua Textract thật.

## Checklist bàn giao và nghiệm thu

- [x] TV4 rà soát retry/callback, bảo toàn OCR và chống lặp thông báo trên ứng viên.
- [x] TV4 chạy lại test sạch, kiểm tra ASL qua AWS và đối chiếu workflow đang chạy.
- [x] Chuẩn bị bộ mẫu và ghi đáp án đối chiếu bên dưới. Bộ mẫu có ba PDF dữ liệu giả và ba ảnh do người dùng cung cấp.
- [x] **Quân chốt phương án tích hợp và nhận phụ trách triển khai.** Sau review code, Quân sẽ tích hợp toàn bộ nhánh `thach/plan-tv-completion` và phụ trách Terraform plan cùng deployment.
- [x] **Quân thực hiện tích hợp.** Đã xác minh commit hoàn tác, commit merge nhánh bàn giao và bản tích hợp trên GitHub `main` ở `138cacd`.
- [x] **Quân triển khai bản tích hợp lên AWS dev.** Nhật ký TV5 xác nhận Terraform apply và đối chiếu gói Lambda. Kiểm tra độc lập đã thấy hai bước Notification có `execution_id`, hai bước Textract có retry throttling và mã Lambda Notification khớp bản trên `main` đã rà soát.
- [x] **Chạy hai lượt Textract đã thống nhất.** Upload một hóa đơn tiếng Anh và một bảng điểm tiếng Anh dữ liệu giả, mỗi mẫu một lần.
- [x] **Kiểm tra phân luồng OCR trên AWS dev.** Chạy hai luồng Textract từ S3. Kiểm tra ba nhánh `VIETOCR`, `PDF_TEXT`, `PDF_TEXT+VIETOCR` qua Lambda OCR trên hồ sơ thử cô lập. Có JSON gốc trên S3 và kết quả trong DynamoDB. Chuyển TV3 các trường hóa đơn chuẩn hóa sai hoặc còn thiếu.
- [x] **Kiểm tra `NEEDS_REVIEW` qua Lambda Document API trên dev.** Xác nhận ngày trên bản ghi thử. `confirmed` được cập nhật. Trạng thái, `extracted`, `warnings` và hai object S3 giữ nguyên.
- [x] **Xác nhận bản sửa trên giao diện dev đã đăng nhập.** Đăng nhập qua Cognito, tải một PDF có lớp chữ và xem bản gốc bên cạnh. Giao diện lưu ngày `2025-04-03` và hiển thị lại sau khi tải lại trang. Kết quả OCR ban đầu, cảnh báo và byte PDF gốc giữ nguyên. Bản ghi và execution có trong nhật ký bên dưới.
- [x] **Kiểm tra SES tiếp nhận và chống gửi trùng.** Hai bản ghi có `SENT` và `MessageId`. Gọi lại đúng sự kiện bảng điểm trả `SKIPPED_DUPLICATE` và giữ nguyên `MessageId`.
- [ ] **Người giữ hộp thư thử xác nhận thư đến.** Mỗi `MessageId` xuất hiện một lần trong log Lambda. SES chưa cấu hình sự kiện giao thư cho danh tính gửi. Lượt này không có quyền đọc hộp thư nhóm.
- [x] **Kiểm tra timeout mô phỏng và nhánh lỗi ghi dữ liệu thật.** `TestState` nhận lỗi giả lập `States.Timeout` và đi tới `HandleFailure`. Chạy state đó trên hồ sơ thử cô lập xác nhận DynamoDB ghi `FAILED` và `error_reason.Error = States.Timeout`.
- [ ] **Nếu cần timeout thật, chạy riêng trên môi trường thử đã được nhóm duyệt.** Lượt hiện tại chưa để job thật chờ hết thời hạn callback.
- [x] **Ghi biên bản sau smoke.** Mã tài liệu, trạng thái, MessageId và các mục còn mở được lưu dưới đây. Retry/DLQ của SQS thuộc TV2.

### Bộ mẫu và đáp án đối chiếu

File nằm trong `mau-kiem-thu-tv4/` ở workspace AWS, cùng cấp với repo. Đáp án dưới đây lấy từ nội dung file. Với ba ảnh do người dùng cung cấp, chưa chạy OCR trên chính các ảnh đó. Ảnh bảng điểm có thông tin sinh viên. Dùng giá trị thay thế tại đúng vị trí trên ảnh hoặc xác nhận quyền dùng mẫu gốc trước khi tải lên dev.

| File mẫu | Loại tải lên và nhánh dự kiến | Giá trị đối chiếu | Trạng thái mong đợi |
| --- | --- | --- | --- |
| `hoa-don-tieng-anh-scan.png` | `INVOICE` → Textract Expense Analysis, chọn tiếng Anh nếu có tùy chọn | Số `ENV10`, bên bán `Acme Inc.`, ngày `2013-03-08`, tổng `225.00 GBP` | Mục tiêu `SUCCEEDED` khi đọc đủ và độ tin cậy đạt ngưỡng. Nếu `NEEDS_REVIEW`, ghi cảnh báo để đối chiếu. |
| `bang-diem-tieng-anh-mau.pdf` | `TRANSCRIPT` → Textract Document Analysis (`TABLES`, `FORMS`) | `Alex Morgan`, `TV4-EN-001`, năm `2025-2026`, GPA `3.67`. Ba môn `CS101` điểm `95`, `MA102` điểm `88`, `ST103` điểm `91`, đều 3 tín chỉ. | Có đủ ba dòng môn và mã sinh viên. Mục tiêu `SUCCEEDED` khi các trường và độ tin cậy đạt. |
| `bang-diem-scan.jpeg` | `TRANSCRIPT` → Textract Document Analysis (`TABLES`, `FORMS`) | Đối chiếu mã sinh viên trực tiếp với mẫu được phép dùng. Dòng `Triết học Mác - Lênin` có điểm `L1` là `8.0`, dòng `Đại số tuyến tính 1` có `L1` là `10.0`. | Có các dòng môn để đối chiếu. Bố cục chia hai khối cột và tiêu đề `HT`/`L1` có thể dẫn đến `NEEDS_REVIEW`. Nếu thiếu môn hoặc thiếu điểm, ghi rõ dữ liệu thiếu và cảnh báo trước khi chốt ca. |
| `hoa-don-tieng-viet-scan.png` | `INVOICE` → `VIETOCR`, chọn tiếng Việt nếu có tùy chọn | Số `00000790`, bên bán `Công ty TNHH Thương mại và Dịch vụ Landmark One`, ngày `2025-05-28`, tổng `2.166.480 VND` | Mục tiêu đọc đúng các trường trên. Có thể vào `NEEDS_REVIEW` nếu bảng hoặc chữ song ngữ tạo cảnh báo. |
| `hoa-don-pdf-co-chu.pdf` | `INVOICE` → `PDF_TEXT`, để thứ tự ngày `AUTO` | Số `TV4-001`, bên bán `Công ty TNHH Minh Họa`, tổng `250.000 VND`, ngày in `03/04/2025` | `NEEDS_REVIEW` với `AMBIGUOUS_DATE`, `PDF_TEXT_UNSCORED` và `extracted.invoice_date` trống. Sau xác nhận, `confirmed.invoice_date = 2025-04-03`. |
| `hoa-don-pdf-tron-chu-va-scan.pdf` | `INVOICE` → `PDF_TEXT+VIETOCR`, để thứ tự ngày `AUTO` | Số `TV4-002` ở trang chữ. Tổng `250.000 VND` nằm ở trang ảnh. Ngày in `03/04/2025`. | `NEEDS_REVIEW` với `AMBIGUOUS_DATE` nếu đọc đúng ngày như in. Xác nhận tổng tiền xuất phát từ trang scan và `page_sources` gồm `PDF_TEXT`, `VIETOCR`. |

Khi thử xác nhận trên `TV4-001`, lưu ngày **3 tháng 4 năm 2025** qua giao diện. So sánh trước và sau thao tác. `confirmed.invoice_date` phải là `2025-04-03`. `extracted.invoice_date` vẫn trống, trạng thái OCR vẫn là `NEEDS_REVIEW`, `warnings` giữ nguyên và dữ liệu của file gốc cùng JSON OCR trên S3 giữ nguyên.

Đã kiểm tra `TV4-001` bằng hai ca tích hợp local trên bản sao ứng viên `7544c17`, dùng chính PDF trong bộ mẫu với S3, SQS và DynamoDB giả lập. Cả hai ca đạt từ xử lý PDF đến xác nhận và so sánh byte của hai object S3. Request xác nhận trong test gửi các trường giống biểu mẫu, bỏ metadata `confidence` của dòng OCR. Với `TV4-002`, đã kiểm tra hai nguồn trang, số hóa đơn, bên bán, tổng tiền và `AMBIGUOUS_DATE` bằng parser thật với kết quả nhận dạng trang ảnh giả lập.

Mẫu bảng điểm tiếng Anh đã được xác minh là PDF A4 một trang chứa ảnh scan. Bốn test parser bảng điểm trên checkout local đều đạt với fixture. Kết quả Textract trên chính PDF mới sẽ được ghi khi chạy thật.

### Thứ tự thực hiện khi nhóm chốt lịch

1. Trên giao diện dev, tải `hoa-don-tieng-anh-scan.png` một lần với loại Hóa đơn và `bang-diem-tieng-anh-mau.pdf` một lần với loại Bảng điểm. Ghi `document_id` và `execution ARN`, rồi so với đáp án ở trên và kết quả S3/DynamoDB. Hỏi nhóm trước khi chạy thêm lượt Textract.
2. Chọn một execution đã gửi thông báo để kiểm tra SES. Xác nhận hộp thư nhận một email và bản ghi có `notification_state = SENT` cùng `notification_message_id`. Dùng lại payload từ bước `SendCompletionNotification` của execution đó để gọi Lambda Notification một lần. Kỳ vọng trả `SKIPPED_DUPLICATE`, không có thư thứ hai và `notification_message_id` giữ nguyên.
3. Đối chiếu timeout và nhánh lỗi bằng bằng chứng `TestState` đã có. Với ca timeout thật được nhóm duyệt trong môi trường thử cô lập, ghi `HandleFailure`, `FAILED` và `error_reason`. Giữ nhật ký timeout mô phỏng riêng với timeout quan sát trên execution thật.

### Nhật ký nghiệm thu AWS dev

Đã upload hai mẫu tiếng Anh, mỗi file đúng một lần. Tạo bản ghi `UPLOAD_PENDING` cho người dùng thử rồi upload vào S3 để chạy luồng Validate → SQS → Step Functions. Hai execution đều kết thúc `SUCCEEDED` ở cấp workflow và đi qua nhánh Textract tương ứng. Lượt này kiểm tra từ S3 trở đi. Phần đăng nhập/giao diện, hộp thư nhận thực tế và timeout thật được theo dõi riêng.

Lượt bổ sung tạo hồ sơ OCR thử ở trạng thái `PROCESSING` để Validate bỏ qua upload. Gọi Lambda OCR trực tiếp và lưu kết quả bằng biểu thức DynamoDB của workflow đang deploy. Ca xác nhận gọi Lambda Document API bằng hồ sơ thử. Lượt này dùng dịch vụ AWS thật, không kích hoạt thêm Textract, gửi email hoặc sửa hạ tầng.

| File hoặc ca nghiệm thu | Commit triển khai | Document ID / Execution ARN | Trạng thái / MessageId | Kết quả và bằng chứng |
| --- | --- | --- | --- | --- |
| `hoa-don-tieng-anh-scan.png` | Bản dev đã tích hợp | `4f5e022b-af98-4579-b00a-d1807f87b50a` / execution `doc-d982f474b55cbe378a59c48bcead1e5b` | `NEEDS_REVIEW` / `010e01a28d0ce8aa-afb71589-8a64-48cb-9699-f0a80582b0c0-000000` | Đi đúng nhánh Textract, có JSON gốc trên S3 và trích xuất trong DynamoDB. Đúng số `ENV10`, bên bán `Acme Inc.` và tổng `225`. Kết quả chuẩn hóa thiếu ngày và tiền tệ, có cảnh báo `INVALID_DATE`, `MISSING_REQUIRED_FIELD` và `TOTAL_MISMATCH`. JSON gốc có ngày `08-Mar-2013`/`2013-03-08`, tổng `£225.00` và mã `GBP`. Chuyển TV3 đối chiếu parser. Execution hoàn thành sau 162,03 giây. |
| `bang-diem-tieng-anh-mau.pdf` | Bản dev đã tích hợp | `3c79444c-df5c-4c9a-ba86-8b538072006c` / execution `doc-1b1204d5abca76e24d929aa536b199ea` | `SUCCEEDED` / `010e01a28d0ab7e9-38d79c94-bbe4-47a0-abe2-cb56d02872fc-000000` | Đạt trên AWS dev. Textract đọc đúng `TV4-EN-001`, GPA `3.67`, điểm của `CS101`, `MA102`, `ST103` là `95`, `88`, `91`. Có JSON gốc trên S3 và kết quả trong DynamoDB. |
| `hoa-don-tieng-viet-scan.png` | Bản dev đã tích hợp | `15bb2fe5-9e43-49e8-b92c-f1ad1f5fab16` / gọi Lambda trực tiếp | `NEEDS_REVIEW` | Đi đúng `VIETOCR`, đọc đúng ngày `2025-05-28`. OCR gốc có tên bên bán, số `00000790` và tổng `2.166.480`. Kết quả chuẩn hóa lấy `(Seller):` làm tên bên bán và bỏ trống số hóa đơn, tiền tệ, tổng. Chuyển TV3 đối chiếu parser. |
| `hoa-don-pdf-co-chu.pdf` | Bản dev đã tích hợp | `7bf02a7c-e181-42ec-9de0-316db14e086e` / gọi Lambda trực tiếp | `NEEDS_REVIEW`, `review_version = 1` | Đi đúng `PDF_TEXT`, có `AMBIGUOUS_DATE` và `PDF_TEXT_UNSCORED`. API lưu `confirmed.invoice_date = 2025-04-03`. `extracted`, `warnings`, trạng thái và byte của file gốc cùng JSON OCR trên S3 giữ nguyên. |
| `hoa-don-pdf-co-chu.pdf` qua giao diện đăng nhập Cognito | Bản dev đã tích hợp | `142e9dd6-5a07-4005-a945-a51a9126b197` / execution `doc-47f741e5f5f8910869b197d8c9c06c0f` | `NEEDS_REVIEW`, `review_version = 1` | Upload HTTP 200. Workflow `SUCCEEDED`, nhánh `PDF_TEXT`, không qua bước chờ Textract. Lưu xác nhận qua giao diện trả HTTP 200. Ngày `2025-04-03` giữ nguyên sau khi tải lại, ngày OCR ban đầu vẫn trống, cảnh báo vẫn xem được và PDF gốc không đổi byte. Notification trả `SENT`. |
| `hoa-don-pdf-tron-chu-va-scan.pdf` | Bản dev đã tích hợp | `656bb4b8-9246-4599-9636-858cd73876d9` / gọi Lambda trực tiếp | `NEEDS_REVIEW` | Đi đúng `PDF_TEXT+VIETOCR`, nhận đủ hai nguồn trang, đọc đúng số `TV4-002` và tổng `250.000 VND`, có `AMBIGUOUS_DATE`. |
| SES gọi lại cùng sự kiện | Bản dev đã tích hợp | Cùng execution bảng điểm ở trên | `SKIPPED_DUPLICATE` | Đạt trên AWS dev. Gọi lại đúng payload của bước `SendCompletionNotification` một lần. DynamoDB vẫn `SENT` và giữ nguyên `notification_message_id`. Việc thư đến hộp thư nhóm cần đối chiếu thêm. |
| OCR hết thời gian chờ / nhánh lỗi | Bản dev đã tích hợp | `994308b2-a980-407f-af02-cb77573bb00a` / TestState | `FAILED` | Timeout giả lập trả `CAUGHT_ERROR` → `HandleFailure`. Chạy riêng `HandleFailure` trên dev ghi `FAILED` và `error_reason.Error = States.Timeout` thật trong bảng Documents, rồi trả bước kế tiếp `SendFailureNotification`. Lượt này chưa gửi email lỗi hay chạy timeout thật. |
