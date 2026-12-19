# Hoàn thiện kế hoạch TV1–TV4 trước khi deploy lần cuối

> Bản bàn giao trước triển khai, lưu theo thời điểm viết PR. Xem [nhật ký TV5 ngày 19/12](../tv5/DEV_HISTORY.md) để biết phiên bản đang chạy trên dev và phần cần nghiệm thu.

Nhánh `thach/plan-tv-completion` vào `main`.

PR này làm hết phần code trong danh sách việc của TV1 đến TV4 và đưa lại 7 commit đã bị revert ở `47fcba0`.
Nhánh đã merge `main` sẵn nên bấm merge là đủ, không phải revert `47fcba0` bằng tay. Dùng **merge commit** hoặc
**squash**, đừng rebase.

Trên AWS mới có Lambda `idp-dev-validate` chạy code của nhánh này. Các phần khác chưa deploy.

## Mỗi người xem giúp phần của mình

**TV1: `frontend/`, `lambdas/document-api/`, `infra/tv1.tf`**
- [ ] Màn hình chờ OCR: hiện bước đang chạy và thời gian đã chờ, giãn dần nhịp hỏi trạng thái, dừng sau 20 phút.
- [ ] Lý do `NEEDS_REVIEW` và so sánh bản gốc với bản đã sửa.
- [ ] Danh sách tài liệu xếp mới nhất trước, đọc qua index mới `GSI-user-created`. Định dạng `next_token` đã đổi.
- [ ] Đăng nhập hai tài khoản thật, thử mở tài liệu của nhau. Hiện mới có test tự động.

**TV3: `lambdas/vi_ocr/`, `lambdas/parse/`, `lambdas/start-job/`**
- [ ] Image biên dịch sẵn bytecode và log riêng thời gian nạp model, nhận dạng.
- [ ] Parser hóa đơn: không lấy người mua làm nhà cung cấp, đọc tiêu đề song ngữ và tiêu đề có số hóa đơn.
- [ ] `StartJob` dùng token theo từng lần xử lý, báo lỗi rõ khi callback đã dùng.
- [ ] Số đo trong `scripts/ocr_benchmark/RESULTS.md`.

**TV4: `infra/step_functions/`, `infra/modules/tv4/`, `lambdas/notification/`**
- [ ] Email giữ chỗ trên bản ghi Documents trước khi gửi để không gửi trùng. SES lỗi 5xx thì không gửi lại, trả `UNKNOWN_DELIVERY`.
- [ ] State machine truyền `execution_id` cho notification và thử lại khi gặp `NotificationRetryableError`.
- [ ] Nhánh lỗi ghi `sfn_execution_id` vào bản ghi.

**TV5 / người deploy: `infra/`**
- [ ] Đọc mục Deploy bên dưới và xem `terraform plan`.

## Kết quả kiểm thử

| Kiểm thử | Kết quả |
|---|---|
| Python trên máy | 606 test và 25 subtest đạt |
| Frontend | 27 test đạt |
| Terraform (mock provider) | 8 test stack chính, 5 test `tv2-dev` đạt |
| AWS thật, file bị từ chối | 8/8 đúng lý do |
| AWS thật, S3 event trùng, SQS message trùng, message lỗi vào DLQ | Cả ba đạt |
| OCR lần đọc đầu, Docker trên máy | khoảng 11 giây còn khoảng 6 giây |
| Độ chính xác OCR trên 48 hóa đơn giả lập | Không đổi so với bản trước |

Chi tiết: `docs/tv2/IMPLEMENTATION_STATUS.md` và `scripts/ocr_benchmark/RESULTS.md`.

## Deploy

Chạy từ máy đang giữ Terraform state. Chạy ở máy khác sẽ tạo trùng tài nguyên.

1. `python scripts/build_lambda_layer.py`. Thiếu file này thì `terraform plan` dừng và báo lỗi.
2. Build và push image OCR theo `lambdas/vi_ocr/README.md`, cập nhật `vi_ocr_image_digest`.
3. Điền `alert_email` trong `terraform.tfvars`, rồi bấm xác nhận trong email SNS gửi tới. Hiện topic cảnh báo chưa có ai đăng ký.
4. Chạy `terraform plan` và đọc trước khi apply.

Những thay đổi sẽ thấy trong plan:

- Bảng Documents thêm index `GSI-user-created`. Nếu plan báo **xóa hoặc thay thế** bảng hay bucket thì dừng lại, không apply.
- `maxReceiveCount` của hàng đợi xử lý từ 3 lên 5.
- Lambda validate dùng layer chung thay cho gói pypdf kèm trong ZIP đang chạy. Bộ nhớ giữ 256 MB.
- Log của Lambda chuyển sang nhóm `/<project>/<env>/lambda/<tên>`, giữ 7 ngày theo mặc định. Log cũ vẫn ở `/aws/lambda/...`.
- Tổng số alarm là 11, hơn mức miễn phí 10 alarm của CloudWatch.

Nếu apply từ `main` cũ, Lambda validate sẽ quay về bản 128 MB chưa có kiểm tra PDF.

## Chưa làm

- Chạy hóa đơn và bảng điểm hợp lệ từ đầu đến cuối trên AWS. Việc này tốn credit nên cần nhóm quyết.
- Thử email trùng, timeout OCR và redrive DLQ trên AWS.
- Đo image OCR mới trên Lambda thật.

## Hạn chế đã biết

- `StartJob` bị thử lại đúng lúc Parse đang trả kết quả thì tài liệu có thể chờ 15 phút rồi `FAILED`, người dùng phải
  tải lại. Xem `docs/tv4/CONTRACT.md` mục 3.2.
- Khung xem file gốc chưa báo rõ khi không tải được file.
