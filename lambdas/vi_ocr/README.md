# Lambda xử lý hóa đơn tiếng Việt

Step Functions gọi `InspectInvoice` đồng bộ khi có `vi_ocr_image_digest`.
Bảng điểm đi thẳng đến Textract. Nếu chưa cấu hình digest, Terraform bỏ hai
state dành cho container và duy trì đường đi cũ.

- PDF có lớp chữ dùng được trên mọi trang và được nhận diện là tiếng Anh đi tới
  Textract. Nếu có trang cần OCR, Lambda đọc các trang đó rồi xác định ngôn ngữ
  từ nội dung ghép theo thứ tự trang.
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

## Chuẩn bị model cho build

Chạy từ gốc repo. Tải model và tạo mẫu theo [hướng dẫn benchmark](../../scripts/ocr_benchmark/README.md).
Đặt đủ sáu file theo danh sách trong [`models.sha256`](models.sha256).

| Thư mục | File |
| --- | --- |
| `.tools/vi` | `base.yml`, `vgg-transformer.yml`, `vgg_transformer.pth` |
| `.tools/paddleocr-models/PP-OCRv5_mobile_det_infer` | `inference.json`, `inference.pdiparams`, `inference.yml` |

Docker chạy `sha256sum -c models.sha256` trong build. Bước build cũng biên dịch
bytecode của các thư viện và mã Lambda để Python đọc từ image lúc chạy.
PaddleX 3.4.3 tra tên gói OpenCV khi khởi tạo predictor. Dockerfile điều chỉnh
phép tra này cho bản headless cùng phiên bản. Khi nâng cấp PaddleX, kiểm tra lại bước này.

`WARM_MODELS` mặc định là `0`. Dùng `--build-arg WARM_MODELS=1` để kiểm tra
import các thư viện OCR trong lúc build. Detector và predictor phải được khởi
tạo trong tiến trình Lambda vì image chỉ lưu tệp, còn các đối tượng model sống
trong bộ nhớ tiến trình. SnapStart và provisioned concurrency là hai lựa chọn
phía AWS cho phiên bản đã publish. Để giảm chi phí nạp model trong request đầu
tiên cần OCR, cần chuyển bước khởi tạo model sang pha `Init` của Lambda.
[SnapStart](https://docs.aws.amazon.com/lambda/latest/dg/snapstart.html)
· [Provisioned concurrency](https://docs.aws.amazon.com/lambda/latest/dg/provisioned-concurrency.html)

## Build và đo tại máy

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

## Đo thời gian lạnh/nóng

Handler ghi một dòng JSON cho mỗi lần gọi, với `route`, `aws_request_id`,
`elapsed_ms` cho toàn bộ handler và `peak_rss_mib` cho đỉnh bộ nhớ của tiến trình.

- `cold_start` chỉ là `true` ở lần gọi đầu tiên của tiến trình. Nếu lần đầu chỉ
  đọc lớp chữ PDF, lần gọi sau vẫn có thể phải nạp model.
- `runtime_import_ms` đo lần đầu import NumPy, engine và các thư viện OCR.
  `model_load_ms` đo lúc `make_reader` dựng detector và predictor khi cache trống.
  `model_cache_hit` là `true` nếu trang OCR đầu tiên dùng reader đã có trong
  cache. Với lượt gọi chỉ dùng lớp chữ, cờ này là `false` và hai số đo trên bằng `0`.
- `ocr_pages` đếm số trang đưa vào OCR. `render_ms` cộng thời gian raster hóa các
  trang PDF. `preprocess_ms` cộng thời gian chuẩn bị ảnh. `recognition_ms` cộng
  thời gian phát hiện dòng và nhận dạng chữ. `parse_ms` đo thời gian phân tích
  các trường hóa đơn.

Trong CloudWatch Logs Insights, chọn log group của Lambda VietOCR. Đối chiếu
hai dòng có cùng `request_id` để so `Init Duration` trong `REPORT` với thời gian
chạy handler. `Init Duration` đo pha khởi tạo Lambda trước handler khi được ghi
trong `REPORT`. `model_load_ms` và `recognition_ms` nằm trong `elapsed_ms` của
handler, lần lượt đo thời gian dựng model và thời gian suy luận. So sánh các lần
gọi cùng `route` và `ocr_pages` để đọc chênh lệch giữa cache trống và cache nóng.
[Các trường log Lambda](https://docs.aws.amazon.com/lambda/latest/dg/python-logging.html)

```text
fields coalesce(aws_request_id, @requestId) as request_id
| filter ispresent(route) or @type = "REPORT"
| parse @message /Init Duration: (?<init_duration_ms>[0-9.]+) ms/
| sort @timestamp desc
| display @timestamp, request_id, route, cold_start, model_cache_hit, ocr_pages,
    init_duration_ms, runtime_import_ms, model_load_ms, render_ms, preprocess_ms,
    recognition_ms, parse_ms, elapsed_ms, peak_rss_mib, @duration
```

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
