# OCR local và đo theo từng tài liệu

## Mở web

```bash
npm --prefix frontend run dev:ocr
```

`dev:ocr` dùng backend loopback của máy phát triển. Image target `lambda`
và workflow Step Functions vẫn dùng các handler AWS hiện có. Bản deploy từ
nhánh này có thể dùng các thay đổi trong parser Lambda, nhưng lớp tách vùng
bảng, chọn OCR và đọc lại của backend local cần một bước tích hợp riêng
vào luồng AWS.

Web mặc định mở tại http://localhost:5173/. Nếu cổng đang bận, terminal in
cổng loopback kế tiếp còn trống. Lệnh build target `local` từ Dockerfile
VietOCR. Target này kế thừa image OCR dùng cho Lambda và thêm API loopback
cùng phiên bản pypdf của Validate và Tesseract với dữ liệu Anh–Việt từ kho SPAL.
Chuẩn bị Docker, Node.js 20+ và sáu tệp model đúng mã băm theo [hướng dẫn VietOCR](../lambdas/vi_ocr/README.md).
Lệnh mặc định giới hạn container ở 2 CPU và 3008 MiB. Dùng `OCR_WEB_PORT`
và `OCR_BACKEND_PORT` nếu cần chạy song song với một bản dev khác.

Khi Docker không chạy, lệnh tìm runtime Python đã chuẩn bị tại
`.local-ocr/venv`. Để chọn một runtime Python 3.12 khác, dùng
`OCR_PYTHON=/đường/dẫn/python npm --prefix frontend run dev:ocr`. Cài
`requirements-dev.txt`, sau đó cài lock OCR bằng
`python -m pip install --no-deps -r lambdas/vi_ocr/requirements.txt` và áp dụng
bản vá kiểm tra tên gói OpenCV của PaddleX như trong Dockerfile. Nhánh native
ghi phiên bản thư viện và kiểm tra toàn bộ mã băm model lúc khởi chạy.
Cài Tesseract 5 với dữ liệu tiếng Anh và Việt trên máy nếu chạy native.
Ứng dụng cũng nhận cặp tệp Tesseract `eng.traineddata` và `vie.traineddata`
trong `.tools/tessdata/` cho lượt đối chiếu tiếng Việt.
[Cấu hình kho SPAL cho target Docker local](https://docs.aws.amazon.com/linux/al2023/ug/configure-spal-repository.html)

Web nhận đúng byte của tệp đã chọn. Mỗi lần upload tạo một tài liệu
độc lập trong phiên dev. Thời gian đo bắt đầu khi backend nhận tài liệu
để xử lý, sau thời gian upload và đợi hàng. Khi sửa mã Python, khởi động lại
lệnh rồi upload lại cùng tệp.

- **Textract đã lưu** dùng JSON đã đối chiếu SHA-256 toàn bộ byte và loại
  phân tích. Nếu chưa có JSON, backend chuyển sang đường đọc local.
- **PDF local** đọc từ và tọa độ từ lớp chữ. Khi chọn **Tự nhận diện** cho
  hóa đơn ảnh, hệ thống thử đọc Anh–Việt nếu lượt đầu chưa đủ dấu hiệu.
  Với kết quả vẫn chưa rõ, VietOCR được thử và chỉ chọn khi có bằng chứng
  văn bản tiếng Việt. Có thể chọn **Tiếng Việt** để dùng VietOCR trực tiếp.
- Mục **Đối chiếu vùng nghi ngờ** cho biết trang, môn hoặc trường tiền,
  lý do, số lần đầu, số đọc lại nếu có và ảnh cắt từ trang gốc. Ở chế độ
  mặc định, giá trị ban đầu được giữ để người dùng đối chiếu. Kết quả đọc
  trước/sau và bằng chứng ghi vào JSON trong `.local-ocr/evidence/`.
- Trình đọc bảng điểm dùng tiêu đề và vị trí trên từng trang, kể cả tiêu
  đề trải trên hai dòng. Kết quả điểm chữ giữ theo cột. Bố cục chưa ghép
  được hàng hoặc cột cần người dùng xác nhận. Trình đọc tổng tiền kiểm tra
  nhãn thanh toán, các số cạnh nhãn và phép cộng khi thành phần đủ rõ.
  OCR lần hai đọc vùng nghi ngờ cùng nhãn hoặc tiêu đề. Lượt đọc lại cùng
  nguồn được loại khỏi điều kiện tự sửa.

## Lập mức chi Textract

Công cụ cũ vẫn lập được dự toán từ báo cáo lịch sử có dòng
`TEXTRACT_CACHE_MISS`. Luồng OCR có kiểm chứng hiện tại chạy local và
không cần lập dự toán Textract.

```bash
python -m scripts.local_ocr.textract plan \
  --report tests/samples/web_corpus/reports/final-inventory/documents.jsonl \
  --corpus tests/samples/web_corpus \
  --output tests/samples/web_corpus/reports/textract-plan-moi.json
```

Chốt số trang, đơn giá, giới hạn chi phí và tài khoản dev trước khi gọi AWS.
Giá theo vùng Singapore ở bậc đầu là 0,010 USD/trang cho Expense và
0,065 USD/trang cho Tables + Forms. Giá này chưa áp dụng ưu đãi hay thuế và
chưa cộng chi phí lưu trữ hoặc request S3. [Bảng giá khu vực của AWS](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonTextract/current/ap-southeast-1/index.json)

Chế độ `fetch` yêu cầu profile dev, mã tài khoản dự kiến, bucket có tag
`Environment=dev`, mã băm của bản dự toán đã được duyệt và hai giới hạn.
Cần quyền STS, kiểm tra vùng/tag bucket, ghi S3 cho prefix
`local-ocr-capture/` và hai cặp Start/Get Textract. Prefix này tách khỏi
`uploads/` của quy trình ingest. Object vẫn ở S3 sau khi lấy kết quả.

```bash
python -m scripts.local_ocr.textract fetch \
  --plan tests/samples/web_corpus/reports/textract-plan-inventory.json \
  --corpus tests/samples/web_corpus \
  --approve-sha256 "$APPROVED_PLAN_SHA256" \
  --max-pages "$APPROVED_PAGE_COUNT" --max-usd "$APPROVED_USD" \
  --expected-account "$DEV_ACCOUNT" --dev-bucket "$DEV_CAPTURE_BUCKET" --profile "$DEV_PROFILE"
```

Script dùng API bất đồng bộ Expense hoặc Tables + Forms, nối đủ các trang
phản hồi và lưu vào `.local-ocr/textract/`. Cache ghi theo từng hồ sơ và đã
có cache thì bỏ qua lượt gọi. Thời gian sẵn sàng của Textract trong cache
được đo bằng polling, có độ phân giải khoảng 3 giây và chưa bao gồm upload
S3. Đo trực tiếp SQS, Step Functions, Lambda lạnh/nóng và trải nghiệm web
cần chạy quy trình AWS dev riêng. [Hướng dẫn đo bộ nhớ Lambda](https://docs.aws.amazon.com/lambda/latest/dg/configuration-memory.html)

## Đo A/B và chấm bằng Excel

Đáp án tổng tiền và điểm môn được khóa trong
`tests/samples/web_corpus/reference-verification.json`. Thư mục
`tests/samples/` chứa dữ liệu thử và báo cáo của từng máy, được Git bỏ qua.
Các mục `verified` được chấm, `absent` ghi trường trống trên bản gốc và
`uncertain` ghi mục chưa xác minh được. Một số bảng điểm chỉ có đáp án
một phần. Đo trên đúng corpus này và dùng lựa chọn `split=holdout` trong
danh mục khi xét điều kiện bật tự sửa.

```bash
export PADDLE_PDX_CACHE_HOME=/tmp/idp-paddlex
export PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True HF_HUB_OFFLINE=1
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=2

python -m scripts.local_ocr.benchmark --verification off \
  --output tests/samples/web_corpus/reports/run-a
python -m scripts.local_ocr.benchmark --verification apply \
  --output tests/samples/web_corpus/reports/run-b
python -m scripts.local_ocr.report_verification \
  --before tests/samples/web_corpus/reports/run-a/documents.jsonl \
  --after tests/samples/web_corpus/reports/run-b/documents.jsonl \
  --reference tests/samples/web_corpus/reference-verification.json \
  --csv tests/samples/web_corpus/reports/cham-ocr.csv \
  --summary tests/samples/web_corpus/reports/so-sanh-luot-moi.json \
  --labels A-moi B-moi
```

Thêm `--fresh` khi cần đọc lại trực tiếp từ tệp bằng bộ đọc local. Chế độ này
bỏ qua JSON Textract đã lưu và đánh dấu `fresh_read` trong từng dòng JSONL.

Bật `apply` trong phép đo B để thử các đề xuất tự sửa có bằng chứng.
Web dùng chế độ cảnh báo. Có thể đo `warn` để đối chiếu trạng thái thực tế
trên web. Mỗi lần chạy xuất một JSONL cùng dữ liệu tọa độ, nguồn nhận dạng
và thời gian đọc lại. Cặp A/B phải dùng đúng hash tệp và phân vùng corpus.
CSV UTF-8 có BOM, thêm hàng vào cuối tệp với nhãn lượt chạy mới.

Khi dùng bộ mẫu local đã chuẩn bị, báo cáo kiểm chứng và CSV ở
`tests/samples/web_corpus/reports/kiem-chung-ocr.md` và
`tests/samples/web_corpus/reports/cham-ocr.csv`.
