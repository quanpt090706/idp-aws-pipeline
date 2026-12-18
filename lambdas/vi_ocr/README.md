# Lambda xử lý hóa đơn tiếng Việt

Step Functions gọi `InspectInvoice` đồng bộ khi có `vi_ocr_image_digest`.
Bảng điểm đi thẳng đến Textract. Nếu chưa cấu hình digest, Terraform bỏ hai
state dành cho container và duy trì đường đi cũ.

- Hóa đơn tiếng Anh có lớp chữ nhận diện được đi tới Textract. Với ảnh hoặc trang
  scan, Lambda phải đọc ảnh để có tín hiệu ngôn ngữ, nên tài liệu tiếng Anh
  dạng này có thể tốn thêm một lần suy luận trước khi gọi Textract.
- PDF tiếng Việt dùng tọa độ của lớp chữ có sẵn. Trang thiếu chữ, lỗi mã hóa
  hoặc chỉ có tiêu đề trên nền ảnh được render rồi đọc bằng PP-OCRv5 Mobile
  và VietOCR Transformer. Trường `page_sources` trong JSON trên S3 lưu nguồn
  từng trang theo thứ tự gốc.
- Nếu thiếu tín hiệu ngôn ngữ, chuyển sang Textract trừ khi người dùng chọn
  tiếng Việt. Parser tiếp tục kiểm tra lựa chọn, ngôn ngữ, loại tài liệu và ngày.
  Trường hợp chưa rõ chuyển sang `NEEDS_REVIEW`. Lớp chữ PDF không có điểm
  nhận dạng nên cần xác nhận. API và email không hiển thị điểm OCR giả.
- Xác minh khóa upload, ETag, kích thước và execution đang sở hữu tài liệu
  trước khi xử lý. Tệp gốc và JSON thô ở S3. Step Functions chỉ nhận kết quả
  chuẩn hóa để cập nhật DynamoDB và gọi Lambda thông báo.
- Image xử lý CPU x86_64, bộ nhớ 3008 MiB (giới hạn của tài khoản dev), timeout 300 giây. Giới hạn riêng
  cho ảnh đầu vào là 30 triệu pixel. Tệp nhiều trang vẫn chịu timeout chung.

## Build và đo tại máy

Chạy từ gốc repo. Tải model và tạo mẫu theo [hướng dẫn benchmark](../../scripts/ocr_benchmark/README.md).
Image chỉ dùng model phát hiện dòng, Transformer và hai file cấu hình YAML.
Docker kiểm tra SHA-256 của sáu file trước khi đóng gói. PaddleX 3.4.3 tra
tên gói OpenCV khi khởi tạo predictor. Dockerfile điều chỉnh phép tra này cho
bản headless cùng phiên bản. Khi nâng cấp PaddleX, kiểm tra lại bước này.

```bash
docker build --platform linux/amd64 --provenance=false \
  -f lambdas/vi_ocr/Dockerfile -t idp-vi-ocr:dev .
docker run --rm --network none --read-only --user 1001:1001 \
  --tmpfs /tmp:rw,size=512m --cpus 2 --memory 4g \
  -v "$PWD/scripts/ocr_benchmark/container_smoke.py:/smoke.py:ro" \
  -v "$PWD/tests/samples/ocr/benchmark_vi:/samples:ro" \
  --entrypoint python idp-vi-ocr:dev /smoke.py /samples
```

Script đọc hai PDF có chữ, tự bọc một ảnh trong PDF chỉ chứa ảnh, chạy lại
cùng bản scan khi model đã nạp và đọc một PNG khác. Chạy thêm
`python3 -m pytest -q tests/integration/test_vi_invoice.py` để kiểm tra luồng
qua Moto. Moto dùng biểu thức cập nhật của ASL, chưa chạy dịch vụ Step Functions thật.

## Triển khai trên môi trường dev

Dùng cùng profile và vùng với Terraform. Chỉ tạo riêng ECR cho lần khởi tạo
đầu tiên khi kho chưa tồn tại. Xem trước thay đổi của từng lần apply.

```bash
export AWS_PROFILE=idp-dev
region=$(terraform -chdir=infra output -raw aws_region)
terraform -chdir=infra apply -target=aws_ecr_repository.vi_ocr
repo=$(terraform -chdir=infra output -raw vi_ocr_repository_url)
tag=$(docker image inspect --format '{{.Id}}' idp-vi-ocr:dev | cut -c 8-23)
aws ecr get-login-password --region "$region" | docker login --username AWS --password-stdin "${repo%%/*}"
docker tag idp-vi-ocr:dev "$repo:$tag"
docker push "$repo:$tag"
digest=$(aws ecr describe-images --region "$region" --repository-name "${repo#*/}" \
  --image-ids "imageTag=$tag" --query 'imageDetails[0].imageDigest' --output text)
export TF_VAR_vi_ocr_image_digest="$digest"
terraform -chdir=infra plan
terraform -chdir=infra apply
```

Giữ digest đã triển khai trong `infra/terraform.tfvars` hoặc môi trường của
các lần chạy tiếp theo. Đặt biến về `null` và xem lại plan nếu muốn quay về
Textract. Terraform sẽ gỡ Lambda container khi tắt nhánh này. ECR giữ các image
đã tải. Cập nhật frontend theo [hướng dẫn build](../../frontend/README.md).

Sau khi triển khai, kiểm tra tài liệu giả với `AUTO`, lựa chọn sai, ngày mơ hồ,
tổng tiền lệch, tệp lỗi, truy cập chéo tài khoản và bảng điểm tiếng Anh.
Đối chiếu S3, DynamoDB, lịch sử execution, email và bản xác nhận đọc lại từ API.
Dùng CloudWatch REPORT để lấy Init Duration, Billed Duration và Max Memory Used.
Ước tính riêng Lambda bằng thời gian tính phí nhân dung lượng GB nhân đơn giá
GB-giây cộng phí request, theo [bảng giá AWS](https://aws.amazon.com/lambda/pricing/).
