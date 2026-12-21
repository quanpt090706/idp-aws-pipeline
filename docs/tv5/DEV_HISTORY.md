# Nhật ký tích hợp AWS dev

## 18/12/2026 — OCR tiếng Việt và đối chiếu kết quả

TV5 tích hợp hóa đơn tiếng Việt ở `7a85f9b`. Pipeline đọc lớp chữ PDF bằng PyMuPDF, nhận dạng trang scan bằng PP-OCRv5 và VietOCR, chuyển tài liệu tiếng Anh sang Textract. Người dùng có thể chọn ngôn ngữ, thứ tự ngày tháng và lưu bản xác nhận riêng với kết quả gốc.

Đợt thử trước trên dev có 3 tài liệu `SUCCEEDED`, 2 tài liệu `NEEDS_REVIEW` và 1 tệp `REJECTED`. Đây là mốc đối chiếu cho phiên bản ngày 19/12.

## 19/12/2026 — Tích hợp bàn giao của Thạch

Nhánh `feature/tv5-dev-integration` xuất phát từ `main` tại `47fcba0`. Commit `25c609f` khôi phục phần đã bị hoàn tác. Commit merge `f29fa3c` có nội dung trùng với `thach/plan-tv-completion` tại `ad17a2f`.

| Phần | Thay đổi và cách kiểm tra |
| --- | --- |
| TV1 | Danh sách theo thời gian tạo, chờ tối đa 20 phút và xem bản gốc cạnh biểu mẫu. Giao diện ưu tiên trạng thái chi tiết vừa đọc khi chỉ mục danh sách cập nhật chậm. |
| TV2 | Kiểm tra PDF hỏng, mã hóa, sai định dạng. Validate dùng 256 MiB và trì hoãn giao SQS 2 giây. Ngưỡng chuyển DLQ tăng từ 3 lên 5 lần nhận. [Báo cáo thử riêng của TV2](../tv2/IMPLEMENTATION_STATUS.md) |
| TV3 | Tách thời gian import, nạp model và nhận dạng. Tối ưu image, cải thiện parser và nhận diện PDF hỗn hợp. Khi StartJob đổi task token, Parse thử chuyển kết quả sang token mới sau khi đối chiếu danh tính và lượt xử lý. [Benchmark](../../scripts/ocr_benchmark/RESULTS.md) |
| TV4 | Workflow truyền `execution_id` cho cả hai nhánh email. Notification giới hạn thời gian chờ SDK và lưu `SENT` cùng mã thư khi SES tiếp nhận. Phản hồi mơ hồ được giữ lại để tránh gửi trùng. [Hợp đồng](../tv4/CONTRACT.md) |
| TV5 | Kiểm tra SHA-256 của Layer và danh sách dependency, log retention, alarm lỗi Lambda, sự cố email, SQS và API. Mở rộng CI frontend sang các nhánh bàn giao. |

### Kiểm tra trước triển khai

- [x] Python 3.12 đạt 609 test và 25 subtest. Frontend đạt 28 test và build mock thành công.
- [x] Terraform fmt và validate đạt. Stack gốc đạt 8 kiểm thử mock, stack TV2 đạt 5.
- [x] Container chạy thành công trên 4 mẫu giả lập ở 2 CPU và 3.008 MiB, gồm PDF có chữ, PDF scan và ảnh.
- [x] Đối chiếu dev tại Singapore. Validate đã được TV2 cập nhật trực tiếp lên 256 MiB. Hộp thư SES dùng chung đã xác minh. Hai bước gửi email đang thiếu `execution_id` trước triển khai.

### Kết quả triển khai ngày 19/12

- [x] GitHub Actions đạt 4/4 trên `853a4cf` và sau merge trên `138cacd`. Xem [Python](https://github.com/quanpt090706/idp-aws-pipeline/actions/runs/50450938805), [frontend](https://github.com/quanpt090706/idp-aws-pipeline/actions/runs/50450938622) và [Terraform](https://github.com/quanpt090706/idp-aws-pipeline/actions/runs/50450938613).
- [x] AWS xác thực định nghĩa Step Functions. Terraform áp dụng bản dev tại `ap-southeast-1` với 18 tài nguyên mới, 11 cập nhật, 0 xóa. Đợt tiếp theo thêm 1 đăng ký email SNS đã xác nhận. Plan cuối khớp hạ tầng thực tế.
- [x] Đã đối chiếu 6 ZIP Lambda, Layer và image VietOCR với AWS. Validate 256 MiB, VietOCR 3.008 MiB. Image ECR `integration-853a4cf` có digest `sha256:e5f0a1b9c2ad41c34f7b5be08405a00a50a10e68fd6fa4ea55519265df7bf9fa`.
- [x] Hai bước gửi email đều truyền `$$.Execution.Id`. IAM cho phép Notification đọc, cập nhật Documents và gửi SES. Địa chỉ thử đã xác minh. CloudWatch có alarm cho VietOCR, Notification và lỗi gửi thư.
- [x] `GSI-user-created` đã ACTIVE. Truy vấn Lambda trực tiếp với mã người dùng giả lập trả 200 và danh sách rỗng. API công khai trả 401 khi thiếu đăng nhập. Đã đối chiếu 9 file trên [CloudFront dev](https://d3ejv0fp7mayab.cloudfront.net) với build live.
- [x] S3 trả tên quy tắc `Prefix`, fixture cũ dùng `prefix`. Công cụ preflight chấp nhận cả hai cách viết, vẫn yêu cầu duy nhất tiền tố `uploads/`. Sau sửa đạt 18/18 kiểm tra AWS và 610 test Python cùng 25 subtest.
- [x] Đã tích hợp hai cập nhật tài liệu còn lại ở `3f9cea9` qua `768b469`. [Bản bàn giao TV2](../tv2/PR_PLAN_TV.md) mô tả trạng thái trước triển khai.

### Nghiệm thu TV4

- [x] Nhóm đã thử một hóa đơn và một bảng điểm tiếng Anh qua Textract thật, đối chiếu S3, DynamoDB và SES. Xem [biên bản nghiệm thu TV4](../tv4/HANDOFF.md).
- [ ] Kiểm tra thư thực nhận trong hộp thư thử của nhóm. Đối chiếu `notification_execution`, `notification_state` và `notification_message_id`. Khi phát lại cùng sự kiện, xác nhận không phát sinh thêm thư.
- [ ] Dùng sự kiện lỗi mô phỏng để kiểm tra nhánh thất bại. Ghi bằng chứng đã ẩn danh và tránh đưa task token, URL ký hoặc email cá nhân vào Git.

## 20–21/12/2026 — Các mốc đã kiểm chứng trên AWS dev

- Ngày 20/12 đã tạo dashboard `idp-dev-pipeline` gồm tám biểu đồ và đo tải nhánh tiếng Việt. Xem [số liệu, cách đo và giới hạn](LOAD_REPORT.md).
- Ngày 21/12 đã triển khai thay đổi của PR #12 và #13 tại `d6a4030`. [Đợt kiểm chứng](VERIFICATION_21-12.md) dùng 10 hóa đơn và 10 bảng điểm giả lập qua Textract thật. Lượt này bỏ qua SES cho tài khoản đo. Bằng chứng riêng về SES và các ca còn chờ nằm trong [biên bản TV4](../tv4/HANDOFF.md).
- Đã cấp tài khoản đọc theo phạm vi cho [TV1](TV1_ACCESS.md), [TV3 và TV4](TEAM_ACCESS.md). Mỗi thành viên tự thiết lập MFA. Không đưa mật khẩu hoặc tệp đăng nhập vào Git.
- AWS Budgets có ngân sách `idp-monthly` 10 USD/tháng, ba cảnh báo và năm địa chỉ nhận. Ngân sách được quản lý ngoài Terraform. Số địa chỉ đăng ký chưa cho biết bao nhiêu địa chỉ đã xác minh.

## 21/12/2026 — Hóa đơn giảm giá và quyền Lambda

Đã tách quyền cho sáu hàm, thu hồi role dùng chung, triển khai kiểm tra giảm giá và cấu hình Lifecycle trên dev. Xem [thay đổi, kết quả kiểm tra và quy trình triển khai](TV5_HARDENING.md). Bản kiểm tra ngày 21/12 ở trên là mốc trước khi tách role.
