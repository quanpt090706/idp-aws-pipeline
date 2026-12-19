# TV2 contract triển khai — 1.0

Đây là contract dùng để code/test TV2 theo lựa chọn đã được người phụ trách TV2 chấp thuận.
TV1/TV4/TV5 cần xác nhận khi ghép hệ thống; không đồng nghĩa mọi thành viên đã duyệt Giai đoạn 0.

| Nội dung | Quy ước |
| --- | --- |
| Upload key | `uploads/{user_id}/{document_id}/{file_name}`, tên file không có slash/backslash/control char, tối đa 255 ký tự |
| ID | 1–64 ký tự ASCII chữ/số/underscore/hyphen; TV1 tạo document_id mới mỗi lần upload |
| Loại file | PDF/JPG/JPEG/PNG, không phân biệt hoa thường; magic bytes khớp đuôi |
| Kích thước demo | 1–10485760 byte (10 MiB); giới hạn cấu hình được ở Validate |
| Loại tài liệu | `INVOICE` hoặc `TRANSCRIPT` từ Documents do API TV1 tạo |
| DynamoDB key | `PK=USER#{user_id}`, `SK=DOC#{document_id}`, đọc strongly consistent |
| Chuyển trạng thái TV2 | Chỉ `UPLOAD_PENDING → QUEUED/REJECTED`, update có điều kiện |
| `QUEUE_DELAY_SECONDS` | Validate trì hoãn giao message SQS (mặc định 2 giây, phạm vi 0–900 giây) để có thời gian cập nhật `QUEUED` trước khi Starter nhận message |
| Bản ghi TV1 tạo | user_id, document_id, file_name, document_type, status, created_at, updated_at; nên có s3_key đúng key đã ký |
| Trường QUEUED | size_bytes, content_type, s3_key, object_etag, queued_at, updated_at |
| Trường REJECTED | reject_reason, reject_detail, rejected_at, updated_at |
| Retry chủ động | Chỉ attempt=1; redrive không tăng attempt |
| State machine | Standard; TV4 đổi QUEUED → PROCESSING có điều kiện, giữ trường ingestion |

Đuôi file lấy từ dấu chấm cuối cùng, thống nhất ở Validate và Starter;
ví dụ `.pdf`/`..PDF` vẫn có đuôi `.pdf`, chỉ được chấp nhận khi nội dung qua kiểm tra.
Đây là quy tắc hiện có được giữ nhất quán, không bổ sung định dạng file mới.

Mẫu SQS body nằm ở `tests/fixtures/sqs_message.json`, input workflow ở
`tests/fixtures/step_functions_input.json`. Đây là dữ liệu giả,
không phải mẫu đã thu từ AWS. Body gồm schema_version, document_id, user_id, document_type,
bucket, key đã decode, file_name, content_type, size_bytes, etag, attempt, request_id, queued_at.
Ba fixture S3/SQS/workflow cùng mô tả một object `hóa đơn.pdf`; S3 event chứa key URL-encoded,
còn message/input chứa key đã decode. Các giá trị size/ETag/timestamp vẫn là dữ liệu mẫu.
Serializer escape U+FFFE/U+FFFF cho phù hợp SQS; sau JSON-decode tên file/key vẫn giữ nguyên.

Starter chỉ nhận `schema_version="1.0"`, đối chiếu bucket/key và trường Documents.
Input Step Functions bỏ request_id/queued_at, chỉ lấy 11 trường ổn định trong `app.INPUT_FIELDS`,
serialize theo sort_keys. Tên execution là `doc-` + 32 ký tự đầu SHA256 của JSON
`[user_id, document_id, attempt]`. Cùng tên khác input không được coi là duplicate thành công.
Khi xác minh execution cũ, so JSON đã chuẩn hóa và giữ khác biệt kiểu: `true`, `1`, `1.0`
không được coi là cùng dữ liệu. Khác thứ tự trường hoặc whitespace không làm input khác nhau.

`UPLOAD_PENDING`/thiếu record: retry SQS, chưa StartExecution.
`QUEUED`: gọi StartExecution. `PROCESSING/SUCCEEDED/NEEDS_REVIEW/FAILED`:
chỉ xác minh execution cũ có cùng input, không tạo mới.
`REJECTED`/status lạ/message không khớp: partial failure → DLQ sau maxReceiveCount.

Mã reject: UNSUPPORTED_EXTENSION, FILE_EMPTY, FILE_TOO_LARGE, CONTENT_TYPE_MISMATCH,
CONTENT_MISMATCH, PDF_ENCRYPTED, PDF_CORRUPT, INVALID_DOCUMENT_TYPE.
UI TV1 map reason sang thông báo; không dùng reject_detail làm log công khai.

Thứ tự kiểm tra: đuôi file (theo key) → HEAD đối chiếu size/ETag với event → dung lượng →
Content-Type lưu trên S3 phải đúng nguyên văn giá trị chuẩn của đuôi file (`CONTENT_TYPE_MISMATCH`,
gồm cả upload thiếu Content-Type, chữ hoa hoặc có tham số, vì Lambda OCR so khớp nguyên văn) → magic bytes (`CONTENT_MISMATCH`) → riêng PDF: đọc cả file (≤ 10 MiB, khóa
bằng `IfMatch`) và mở bằng `pypdf`. PDF có từ điển `/Encrypt` bị từ chối `PDF_ENCRYPTED`
(kể cả loại chỉ có mật khẩu chủ sở hữu, vì Textract không nhận PDF có mật khẩu); PDF không
mở được hoặc không có trang bị từ chối `PDF_CORRUPT`. Nếu object đã bị thay sau event,
Validate ném lỗi thay vì ghi REJECTED, để event của object mới quyết định trạng thái.

Giới hạn khi đọc PDF (chống file cố tình làm cạn tài nguyên): mỗi stream giải nén tối đa 20 MiB;
xref stream và lần dựng lại xref tối đa 200.000 mục (bảng xref dạng cổ điển không có trần riêng
ngoài giới hạn 10 MiB của file); cây trang sâu tối đa 50 và 20.000 nút. Các trần này tính theo
từng stream/cấu trúc, chưa có trần tổng cho cả file, nên một PDF độc hại vẫn có thể làm Lambda
Validate (256 MB, 30 giây) hết bộ nhớ hoặc hết giờ. Khi Lambda bị dừng (hết giờ/hết bộ nhớ) hoặc
pypdf ném `MemoryError` (được ném lại, không ghi `PDF_CORRUPT`): tài liệu giữ `UPLOAD_PENDING`,
Lambda retry tối đa 2 lần rồi đưa event vào hàng đợi `validate-failures` (có alarm). Việc kiểm tra
diễn ra trước khi gửi SQS nên không có lần OCR nào bị tính phí.
Hệ thống runtime còn cần IAM phù hợp; contract key không tự chứng minh quyền sở hữu người dùng.

Không thay mô hình JobCallbacks/parser/API của TV3/TV4 trong phần triển khai TV2.
