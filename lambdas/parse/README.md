# TV3 - Textract và parser

TV3 có hai phần tách biệt:

- `parsers/`: chuyển raw Textract JSON thành normalized JSON. Phần này không
  gọi AWS nên có thể chạy hoàn toàn local.
- `../start-job/handler.py` và `handler.py`: khởi động Textract async, nhận
  SNS callback, lấy đủ các trang, lưu raw JSON và tiếp tục Step Functions.

## Chạy local

Từ thư mục gốc của repository:

```bash
python3 -m unittest discover -s tests -v
```

Xem JSON đã chuẩn hóa:

```bash
python3 -m lambdas.parse.local_run invoice tests/fixtures/textract/invoice.json
python3 -m lambdas.parse.local_run transcript tests/fixtures/textract/transcript.json
```

Thử đọc lớp văn bản PDF ở local sau khi cài `requirements-dev.txt`:

```bash
python3 -m lambdas.parse.pdf_text /duong/dan/hoa-don.pdf
```

Kết quả liệt kê văn bản từng trang và `pages_requiring_ocr` cho trang không có
chữ, có quá ít chữ hoặc có dấu hiệu lỗi mã hóa. Ngưỡng tối thiểu 20 chữ cái
hoặc chữ số là quy tắc thử nghiệm. Kết quả còn cần đối chiếu trên tài liệu
thật, nhất là trang chứa cả chữ lẫn ảnh scan. Công cụ này chạy local và chỉ
đánh dấu trang cần OCR.

## Hợp đồng kết quả

Parser trả object gồm `document_type`, `confidence`, `warnings` và `extracted` theo
schema của [hóa đơn](schemas/invoice-result.schema.json) hoặc
[bảng điểm](schemas/transcript-result.schema.json). Trường không tìm thấy là
`null`. Warning là object có tối thiểu `code`, `field`, `message`.

Ngày hóa đơn hợp lệ được lưu dưới dạng `YYYY-MM-DD`. Khi ngày số có hai
cách hiểu, parser trả `AMBIGUOUS_DATE` kèm chuỗi gốc và các giá trị có thể
chọn. Caller có thể truyền `date_order="DMY"` hoặc `date_order="MDY"` vào
`parse_invoice` khi đã biết thứ tự ngày và tháng của tài liệu.

Khi tải lên, `requested_date_order` chỉ là gợi ý. Lambda đối chiếu với định dạng
in trên tài liệu và các ngày thanh toán có nhãn rõ ràng. Nếu có mâu thuẫn,
`DATE_ORDER_MISMATCH` giữ chuỗi gốc và các ngày hợp lệ để kiểm tra. Ngôn ngữ
và loại tài liệu được kiểm tra bằng từ khóa trong OCR. Tín hiệu thiếu hoặc trái
với lựa chọn sẽ đưa tài liệu vào `NEEDS_REVIEW`. Có thể thử luồng này tại máy
bằng `--language vi --requested-date-order DMY` khi chạy `local_run`.

Ngưỡng confidence mặc định là `80.0`. Lambda Parse trả `NEEDS_REVIEW` nếu
độ tin cậy tổng thể dưới ngưỡng hoặc có cảnh báo cần kiểm tra. Thông báo có
`severity=INFO` như `DATE_ORDER_RESOLVED` chỉ giải thích quyết định tự động.
Cảnh báo cũ không có mức độ vẫn cần người kiểm tra.

Hai parser hóa đơn dùng chung kiểm tra trường bắt buộc, độ tin cậy và phép
tính tiền. Khi có đủ dữ liệu, hệ thống đối chiếu số lượng nhân đơn giá,
tổng các dòng và tạm tính cộng thuế. API xác nhận dùng lại các phép tính
trong `parsers/review.py`. Xem [hợp đồng API](../../docs/tv1/API.md#review-and-confirmation).

## Kiểm tra phần tích hợp Giai đoạn 4

Sau khi cài `requirements-dev.txt`:

```bash
python3 -m pytest -q tests/tv3 tests/test_invoice_parser.py tests/test_transcript_parser.py
```

Test sử dụng AWS client giả nên không cần credentials, không gọi mạng và không
phát sinh chi phí AWS.

## Cấu hình AWS cần được TV5 cung cấp

Lambda `StartJob`:

- `SNS_TOPIC_ARN`
- `TEXTRACT_ROLE_ARN`
- `JOB_CALLBACKS_TABLE`

Lambda `Parse`:

- `DOCUMENTS_TABLE` để đọc lựa chọn và ghi kết quả nhận diện khi tài liệu đang xử lý.
- `JOB_CALLBACKS_TABLE`
- `S3_RESULTS_BUCKET`
- `CONFIDENCE_THRESHOLD` (không bắt buộc, mặc định `80.0`)

Contract input/callback chuẩn nằm trong `docs/tv4/CONTRACT.md`. Việc test trên AWS
thật chỉ thực hiện sau khi quyền IAM, SNS subscription và các biến môi
trường trên đã được deploy.

## Smoke test Giai đoạn 4 trên AWS dev

Sau khi TV5 deploy root `infra/` và xác nhận đúng account/region/role, lấy các
giá trị bằng `terraform output`. Chạy một hóa đơn trước:

```bash
python3 scripts/tv3_stage4_smoke.py \
  --file DUONG_DAN_DEN_FILE_HOA_DON.pdf \
  --document-type INVOICE \
  --upload-bucket TEN_UPLOAD_BUCKET \
  --results-bucket TEN_RESULTS_BUCKET \
  --documents-table TEN_DOCUMENTS_TABLE \
  --state-machine-arn ARN_STATE_MACHINE \
  --region us-east-1 \
  --confirm-dev-write
```

Lệnh này cố ý bỏ qua website và TV2 để kiểm tra riêng đoạn:

```text
S3 → Step Functions → StartJob → Textract → SNS → Parse
→ S3 Results → DynamoDB
```

Lệnh chỉ thành công khi execution kết thúc, trạng thái document là `SUCCEEDED`
hoặc `NEEDS_REVIEW`, và raw Textract JSON thật tồn tại trong Results bucket.
Không thêm `--confirm-dev-write` nếu chưa kiểm tra đúng tài khoản AWS dev vì
lệnh sẽ tạo document, upload object và gọi Textract có tính phí theo trang.

## Hóa đơn tiếng Việt (P0.5)

Hàm `parse_invoice_vi(document, date_order=None, handwritten=False)` nhận một hóa đơn gồm
`pages`, mỗi trang là danh sách vùng OCR chứa `text`, `polygon` (bốn đỉnh x,y) và
`confidence` (0–1). Parser sắp xếp vùng theo hàng và cột rồi trả cùng cấu trúc với
`parse_invoice`. Tên, ngày, tổng tiền và tiền tệ thiếu hoặc không chắc chắn sinh cảnh báo.
Bảng đơn giản có mô tả, số lượng, đơn giá tùy chọn và thành tiền được đối chiếu với tổng.

Lệnh sau đọc một tài liệu từ kết quả benchmark có điểm tin cậy. Bỏ `--id` khi file chỉ
chứa một hóa đơn. Chỉ truyền `--date-order DMY` hoặc `MDY` nếu biết thứ tự ngày tháng.
Với tài liệu viết tay đã biết, thêm `--handwritten` để yêu cầu kiểm tra và bỏ qua
trích xuất bảng chi tiết.

```bash
python3 -m lambdas.parse.local_run invoice-vi tests/samples/ocr/benchmark_vi/parser/transformer-prep.json --id service-degraded-035 --date-order DMY
```
