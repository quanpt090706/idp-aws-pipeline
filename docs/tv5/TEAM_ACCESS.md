# Bàn giao quyền đọc AWS dev cho TV3 và TV4

TV1 có policy xem cấu hình riêng. Xem [hướng dẫn bàn giao TV1](TV1_ACCESS.md).

## Đăng nhập lần đầu

1. Dùng đường dẫn IAM Quân gửi riêng. Đăng nhập bằng tên IAM và mật khẩu tạm, đổi mật khẩu khi AWS yêu cầu.
2. Trên menu tài khoản, chọn **Security credentials → Multi-factor authentication (MFA) → Assign MFA device**. Chọn **Authenticator app**. Đặt tên thiết bị đúng bằng tên đăng nhập, `idp-tv3` hoặc `idp-tv4`. Quét QR và nhập hai mã liên tiếp.
3. Đăng xuất, đăng nhập lại với MFA và chọn **Asia Pacific (Singapore) — ap-southeast-1**. Nếu lỡ đóng trang khi đang gắn MFA, liên hệ Quân để kiểm tra thiết bị tạo dở.
4. Kiểm tra quyền bằng cách mở nhóm log được giao. Một số trang tổng quan AWS yêu cầu quyền liệt kê rộng hơn. Dùng đường dẫn trực tiếp và lệnh bên dưới.

## Phạm vi

| Thành viên | CloudWatch Logs | Kết quả và workflow |
| --- | --- | --- |
| TV3 | `vi-ocr`, `start-job`, `parse` | Đọc JSON mẫu và bản ghi phiên bản Lambda trong thư mục S3 được giao. |
| TV4 | `notification` | Cùng thư mục S3. Xem danh sách lượt chạy của pipeline dev. Chỉ xem chi tiết và lịch sử của 5 lượt thử được duyệt, đọc Documents theo khóa phân vùng thử. |

Các nhóm log hiện tại có dạng `/idp/dev/lambda/<tên>`. Log trước đợt triển khai 19/12 có dạng `/aws/lambda/idp-dev-<tên>`. Mở **CloudWatch → Logs → Log groups**, chọn nhóm và lọc theo thời gian hoặc request ID. Quyền liệt kê cho phép thấy tên các nhóm khác trong vùng. Chỉ chia sẻ số đo đã lọc, giữ kín token, email, dữ liệu người dùng và nội dung execution.

## CLI tùy chọn

Dùng AWS CLI từ 2.32.0 trên máy cá nhân, cùng máy với trình duyệt đã đăng nhập MFA. Thay `idp-tv3` bằng `idp-tv4` nếu bạn là TV4. Chọn vùng Singapore. Khi gặp lỗi quyền, gửi Quân tên thao tác và thời điểm, tránh gửi thông tin đăng nhập.

```sh
aws login --profile idp-tv3 --region ap-southeast-1
aws sts get-caller-identity --profile idp-tv3 --region ap-southeast-1
```

Quân gửi riêng URI bắt đầu bằng `s3://`. Thay `BUCKET` bằng tên bucket trong URI. Thay `PROFILE` bằng tên profile của bạn.

```sh
aws s3 ls s3://BUCKET/team-samples/ --profile PROFILE --region ap-southeast-1
aws s3 cp s3://BUCKET/team-samples/lambda-versions.json ./lambda-versions.json --profile PROFILE --region ap-southeast-1
aws s3 cp s3://BUCKET/team-samples/vi-scan.json ./vi-scan.json --profile PROFILE --region ap-southeast-1
```

### TV3

Đọc `lambda-versions.json` để đối chiếu phiên bản, digest image, bộ nhớ và giờ cập nhật tại thời điểm xuất. File này là ảnh chụp cấu hình. Khi có deploy mới, yêu cầu TV5 cập nhật lại. Lọc log theo khoảng thời gian đo. Nếu nhóm mới trống, kiểm tra log cũ hoặc chờ lượt thử đã được duyệt.

```sh
aws logs tail /idp/dev/lambda/vi-ocr --since 24h --profile idp-tv3 --region ap-southeast-1
```

So sánh cùng một mẫu trong các lượt đầu và lượt sau. Xem cold_start, runtime_import_ms, model_load_ms, recognition_ms và dòng REPORT. Khi chạy xong, dùng `aws logout --profile idp-tv3`.

### TV4

Dùng ARN và tệp khóa Quân gửi riêng. Mở execution đã duyệt theo đường dẫn trực tiếp. Kiểm tra trạng thái, trình tự các bước và email. Dùng lệnh không xuất payload khi chỉ cần xem luồng.

```sh
aws stepfunctions get-execution-history --execution-arn EXECUTION_ARN --no-include-execution-data --profile idp-tv4 --region ap-southeast-1
aws dynamodb get-item --table-name idp-dev-documents --key file://tv4-key.json --projection-expression "document_id, notification_state, notification_message_id, sfn_execution_id" --profile idp-tv4 --region ap-southeast-1
aws logs tail /idp/dev/lambda/notification --since 24h --profile idp-tv4 --region ap-southeast-1
aws logout --profile idp-tv4
```

Mẫu ngày 18/12 có thể thiếu trường gửi thư mới. Đề nghị TV5 thêm ARN sau khi lượt thử mới hoàn tất. Để tạo workflow mới, dùng tài khoản Document Studio được giao và chờ nhóm duyệt chi phí.

## Quân quản lý quyền

- Giữ file `infra/team_access.auto.tfvars` riêng trên máy deploy. Cấu hình `team_readers` nhận tv3 và tv4. `tv4_sample_partition` phải dành hoàn toàn cho dữ liệu giả lập, `tv4_sample_executions` là danh sách tên execution đã duyệt. Chạy plan từ stack gốc và kiểm tra thay đổi trước khi apply.
- Chỉ đưa JSON giả lập hoặc đã ẩn danh vào `team-samples/`. Mọi JSON ở đó hai người đều đọc được. Không đưa bản tải lên hay bản ghi người dùng vào thư mục này.
- Gửi đường dẫn và tên đăng nhập riêng cho từng người. Dùng kênh bảo mật riêng để chuyển mật khẩu tạm. Xóa bản mật khẩu ở máy khi người nhận đã đổi. Kiểm tra MFA trong IAM sau khi họ đăng nhập.
- Khi kết thúc nghiệm thu, thu hồi phiên, vô hiệu hóa đăng nhập và gỡ MFA của đúng người trong IAM. Sau đó loại tên tương ứng khỏi team_readers và duyệt Terraform plan. Giữ cấu hình gốc nếu còn người cần truy cập.
