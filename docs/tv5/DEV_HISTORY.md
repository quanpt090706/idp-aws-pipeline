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

### Nghiệm thu TV4

- [ ] Dùng một hóa đơn và một bảng điểm tiếng Anh đã ẩn danh, mỗi tệp một trang và một lượt Textract. Ghi thời điểm, trạng thái workflow và kết quả đối chiếu S3, DynamoDB, SES.
- [ ] Kiểm tra thư thực nhận trong hộp thư thử của nhóm. Đối chiếu `notification_execution`, `notification_state` và `notification_message_id`. Khi phát lại cùng sự kiện, xác nhận không phát sinh thêm thư.
- [ ] Dùng sự kiện lỗi mô phỏng để kiểm tra nhánh thất bại. Ghi bằng chứng đã ẩn danh và tránh đưa task token, URL ký hoặc email cá nhân vào Git.
