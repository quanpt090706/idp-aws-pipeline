# TV5 – Quyền Lambda, dữ liệu demo và hóa đơn giảm giá

Ngày 21/12/2026 · AWS dev tại Singapore · Mốc đối chiếu [d6a4030](VERIFICATION_21-12.md)

## Giảm giá trên hóa đơn

`discount_amount` là số tiền giảm chung của hóa đơn, cùng đơn vị với `total_amount`. Người dùng nhập **10000** cho khoản giảm 10.000 đồng. Không nhập tỷ lệ phần trăm hoặc số âm. Trường này có thể vắng mặt hoặc bằng null với hóa đơn cũ. Chiết khấu đã trừ trên từng dòng không được trừ thêm lần nữa.

- Tạm tính bằng tổng các dòng trước giảm giá chung. Số phải trả bằng tạm tính trừ giảm giá cộng tiền thuế. Với giảm giá dương, nếu thiếu tạm tính thì cần đủ thành tiền các dòng để đối chiếu. Với hóa đơn có giảm giá, thuế để trống được tính bằng 0. Nếu có thuế, cần điền số thuế thực tế trên chứng từ.
- [Bộ kiểm tra dùng chung](../../lambdas/parse/parsers/review.py) và [schema](../../lambdas/parse/schemas/invoice-result.schema.json) chấp nhận trường mới. Với tạm tính 100.000, giảm 10.000 và thuế 0, API xác nhận 90.000. Nếu gửi 100.000, API trả HTTP 400 kèm `TOTAL_MISMATCH`. Người dùng khác nhận 404. Bản xác nhận được lưu riêng, kết quả OCR gốc vẫn còn.
- TV1 bổ sung trường số trong form, hiển thị chiết khấu khi so sánh, truyền giá trị khi xác nhận và cập nhật hợp đồng API. TV3 nhận diện nhãn giảm giá và số thực trả. Khi có dấu hiệu chiết khấu nhưng không đủ căn cứ, chuyển `NEEDS_REVIEW`. Bộ kiểm tra số học không thể phát hiện một dòng đã bị bỏ sót nếu parser chỉ cung cấp tổng trước giảm.
- Nghiệm thu chung bằng ba mẫu gồm hóa đơn không giảm, hóa đơn giảm có thuế, hóa đơn mờ thiếu số tiền giảm. Kiểm tra cả kết quả tự động, số sau khi xác nhận và kết quả gốc.

## Phạm vi IAM

Khi có VietOCR và `use_lab_role = false`, cấu hình mới có sáu role backend, một role Document API và hai role cho Step Functions và Textract. Mỗi role backend ghi vào nhóm log riêng. Tùy chọn X-Ray chỉ cấp thêm quyền khi bật. Chế độ Academy vẫn dùng LabRole.

| Hàm | Quyền nghiệp vụ theo [cấu hình](../../infra/lambda_access.tf) |
|---|---|
| Validate | Đọc uploads, đọc và cập nhật Documents, gửi SQS xử lý và hàng đợi lỗi Validate |
| Workflow Starter | Nhận và xóa tin trong hàng đợi xử lý, đọc Documents, chạy và tra cứu execution của workflow IDP |
| Start Job | Đọc uploads, bắt đầu Textract, ghi JobCallbacks, chuyển đúng role SNS cho Textract |
| Parse | Đọc kết quả Textract, đọc và cập nhật JobCallbacks, cập nhật Documents, ghi JSON kết quả, trả callback |
| Notification | Đọc và cập nhật Documents, gửi SES từ và đến hộp thư demo |
| VietOCR | Đọc uploads, đọc và cập nhật Documents, ghi JSON kết quả |

Nếu chuyển SES sang gửi từng người dùng, TV4 và TV5 cần cập nhật đồng thời cấu hình người nhận và điều kiện IAM. Trước khi chuyển role, kiểm tra không có dịch vụ ngoài sáu hàm dùng role cũ.

## Dữ liệu và chi phí

[Hai quy tắc S3](../../infra/s3.tf) chỉ áp dụng trên hai bucket Upload và Results ở dev. Bản sao tạm đặt riêng dưới `demo-expiring/` đủ 30 ngày sẽ đến hạn xóa. Tiền tố này nằm ngoài trigger `uploads/`. Không đặt bản gốc hoặc liên kết từ DynamoDB vào đây. Tài liệu thông thường, JSON dưới `user_id=`, mẫu bàn giao `team-samples/` và bucket frontend được giữ nguyên. Không tự chuyển các mẫu cũ vào diện xóa. Multipart upload chưa hoàn thành sau một ngày được hủy trên hai bucket. [Tài liệu AWS về Lifecycle](https://docs.aws.amazon.com/AmazonS3/latest/userguide/lifecycle-configuration-examples.html).

Trong Billing and Cost Management → Budgets → idp-monthly → Email verification, kiểm tra từng địa chỉ. Nếu còn Pending, chủ hộp thư cần mở thư xác minh và đăng nhập đúng tài khoản AWS theo [hướng dẫn AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-email-recipients.html). Không chia sẻ tài khoản quản trị. Chưa gửi lại thư hoặc thay đổi người nhận.

## Kết quả triển khai

- [x] Python đạt 662 test và 29 subtest. Kiểm tra frontend đạt hai tệp chạy bằng Node. Terraform validate và 14 bài kiểm thử giả lập ở stack gốc cùng 5 bài ở stack TV2 đều đạt.
- [x] Đóng gói ZIP cho Document API và Parse. Build lại lớp mã nguồn trên image VietOCR đã kiểm chứng của `d6a4030`, kiểm tra checksum mô hình, import và phép tính giảm giá trong Docker. ECR đã xác minh image `tv5-discount-2a14bb7ea2ff`, digest `sha256:0c27cbbd651ca3cb7a4b321f85a9a4ee0db86c04bb86675dbb3bd312cd3e5e1f`.
- [x] Trước triển khai, SDK đối chiếu bảy Lambda với state. Không có workflow đang chạy, tin nhắn chờ, multipart upload dở hoặc bản sao trong tiền tố sắp hết hạn. Hai bucket chưa có cấu hình Lifecycle trước đó.
- [x] Do đồng bộ toàn bộ state bị timeout, nhóm kiểm tra trực tiếp tài nguyên liên quan và dùng plan có `-refresh=false` cho hai đợt. Đợt đầu dùng `-target` cho bảy hàm và cấu hình Lifecycle, tạo 14 tài nguyên, cập nhật tại chỗ 7 Lambda, không xóa gì. Đợt hai chỉ gỡ role cũ, policy nội tuyến và liên kết policy ghi log sau khi kiểm tra không còn Lambda sử dụng role này. Không xóa bucket, bảng hoặc tài liệu.
- [x] Đọc lại trạng thái, role và bộ nhớ của cả bảy Lambda, đối chiếu mã băm của hai ZIP thay đổi, digest VietOCR và quy tắc trên hai bucket. [12/12 ca IAM Policy Simulator](verification/iam-dev.csv) đạt. Mỗi hàm có một ca cho phép và một ca từ chối.
- [x] Đối chiếu người nhận của cả ba cảnh báo với AWS User Notifications. Cả 5 địa chỉ thuộc ngân sách đều có trạng thái `inactive` tại thời điểm kiểm tra. Chưa gửi lại email.
- [x] Plan sau triển khai đọc trực tiếp 43 tài nguyên thuộc phạm vi bảy Lambda, IAM, Lifecycle và các phụ thuộc, kết quả `No changes`. Plan đối chiếu toàn bộ mã với bản sao state bằng `-refresh=false` cũng trả 0.
- [ ] Đối chiếu trực tiếp toàn bộ dev khi API Gateway phản hồi trở lại. Lần cuối đã dừng plan sau hơn sáu phút chờ `ApiGatewayV2:GetApi`, lệnh CLI riêng cũng timeout. Không có thay đổi cấu hình API Gateway trong hai lần apply. Chưa thể kết luận toàn bộ tài khoản khớp với mã. Không dùng kết quả plan giới hạn để thay thế minh chứng cho toàn bộ hạ tầng.
- [ ] Sau khi TV1 và TV3 hoàn tất, thử hóa đơn giảm giá qua web. Các phép thử Textract và SES trước đây thuộc bản triển khai trước khi tách quyền. Lần này không gọi lại hai dịch vụ để xử lý tài liệu hoặc gửi thư.

## Kiểm tra lại

Từ thư mục gốc, dùng đúng máy quản lý state dev. Không lưu tfvars, state, plan, mật khẩu hay log chứa thông tin tài khoản trong Git.

```bash
.venv/bin/python -m pytest -q
npm --prefix frontend test
terraform fmt -check -recursive infra
terraform -chdir=infra validate
terraform -chdir=infra test
terraform -chdir=infra/tv2-dev test
terraform -chdir=infra plan -input=false -detailed-exitcode
export AWS_PROFILE=idp-dev AWS_REGION=ap-southeast-1
aws iam list-roles --query "Roles[?starts_with(RoleName, 'idp-dev-')].RoleName"
aws lambda list-functions --query "Functions[?starts_with(FunctionName, 'idp-dev-')].[FunctionName,Role]"
for bucket in upload results; do
  name=$(terraform -chdir=infra output -raw "s3_${bucket}_bucket_name")
  aws s3api get-bucket-lifecycle-configuration --bucket "$name" --query Rules
done
account=$(aws sts get-caller-identity --query Account --output text)
aws budgets describe-budget --region us-east-1 --account-id "$account" --budget-name idp-monthly --query Budget.BudgetLimit
aws notificationscontacts list-email-contacts --region us-east-1 --query 'emailContacts[].status'
```

Lệnh cuối liệt kê trạng thái liên hệ của toàn tài khoản. Dùng màn hình ngân sách để xem đúng danh sách người nhận của idp-monthly. Trên Console, vào IAM → Roles, lọc `idp-dev-` để chụp chín role. Vào S3 → bucket Upload hoặc Results → Management → Lifecycle rules để xem hai quy tắc. Trong Lambda → chọn hàm → Configuration → Permissions, đối chiếu Execution role với bảng phân quyền.

Khi bàn giao mã, đưa cả `infra/dashboard.tf`, `infra/team_access.tf`, `infra/lambda_access.tf` và `infra/tests/root.tftest.hcl` vào cùng phiên bản. Không apply lại từ nhánh còn dùng role chung. Giữ tệp biến riêng của máy triển khai để tránh vô tình tắt VietOCR, dashboard hoặc tài khoản đọc.

## Tái hiện kiểm tra quyền Validate

Dùng cùng profile dev ở trên. Cả hai lệnh chỉ mô phỏng phân quyền. Kết quả mong đợi lần lượt là `allowed` và `implicitDeny`.

```bash
role=$(aws lambda get-function-configuration --function-name idp-dev-validate --query Role --output text)
queue=$(terraform -chdir=infra output -raw sqs_processing_queue_arn)
aws iam simulate-principal-policy --policy-source-arn "$role" --action-names sqs:SendMessage --resource-arns "$queue" --query 'EvaluationResults[0].EvalDecision'
aws iam simulate-principal-policy --policy-source-arn "$role" --action-names ses:SendEmail --query 'EvaluationResults[0].EvalDecision'
```

Nếu buổi trình diễn cần kiểm tra lại đường đi của hóa đơn, dùng tài liệu giả, theo dõi cả trạng thái hồ sơ và lịch sử thực thi. Không dựa riêng vào trạng thái workflow để kết luận số tiền được trích xuất đúng.
