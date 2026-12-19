# KẾ HOẠCH CHUYỂN ĐỔI BÓC TÁCH TÀI LIỆU SANG AMAZON BEDROCK
**Dự án**: Intelligent Document Processing Pipeline on AWS (`idp-aws-pipeline`)  
**Người khởi tạo đề xuất**: Thành viên 4 (Data & Orchestration)  
**Mục tiêu**: Thay thế AWS Textract bằng Amazon Bedrock để nhận diện 100% tiếng Việt có dấu, tối ưu chi phí trên tài khoản cá nhân, giữ vững kiến trúc Serverless & Event-Driven.

---

> ### ⛔ NGUYÊN TẮC BẮT BUỘC CHO CẢ NHÓM (STRICT STAGE-GATE)
> 1. **Tuân thủ đúng thứ tự Timeline**: Chỉ làm việc khi giai đoạn trước đó đã nghiệm thu (Pass Gate). **Tuyệt đối ai chưa đến lượt thì không được tự ý sửa code hoặc deploy**, tránh gây xung đột Git, phá vỡ test hoặc làm phát sinh chi phí AWS.
> 2. **Không phá vỡ Contract**: Đầu vào Step Functions (11 trường từ TV2) và bảng DynamoDB `Documents` (TV4) giữ nguyên vẹn 100%.
> 3. **Cấu hình mềm Model**: Tên model Bedrock được quản lý bằng biến môi trường `BEDROCK_MODEL_ID` để Leader toàn quyền quyết định và thay đổi bất kỳ lúc nào.

---

## BẢNG PHÂN CHIA THỨ TỰ TIMELINE VÀ TRẠNG THÁI

```text
[Giai đoạn 0: Leader duyệt] 
            ↓ (Chốt Model & Kế hoạch)
[Giai đoạn 1: TV5 Setup AWS] 
            ↓ (IAM & Model Access xong)
[Giai đoạn 2: TV3 Xử lý Bedrock] 
            ↓ (Lambda & Prompt JSON Schema xong)
[Giai đoạn 3: TV4 Tích hợp Luồng & Dữ liệu] 
            ↓ (265/265 Tests Passed)
[Giai đoạn 4: TV1 Hoàn thiện Web & Cả nhóm E2E Test]
```

---

## GIAI ĐOẠN 0: KICK-OFF & LEADER DUYỆT CẤU HÌNH
* **Người thực hiện**: **Leader**
* **Trạng thái**: Chờ duyệt
* **Quy định đối với TV khác**: **ĐỨNG YÊN**, không chỉnh sửa code hay tạo tài nguyên.

### Đầu việc của Leader:
1. Xem xét bảng so sánh model Bedrock để đưa ra quyết định:
   * **Anthropic Claude 3 Haiku** (`anthropic.claude-3-haiku-20240307-v1:0`): Siêu rẻ (~$0.10/100 tài liệu), tốc độ 1-2s. *Khuyên dùng cho giai đoạn Dev/Test*.
   * **Anthropic Claude 3.5 Sonnet** (`anthropic.claude-3-5-sonnet-20241022-v2:0`): Đỉnh cao trích xuất bảng biểu phức tạp/chữ mờ (~$1.00/100 tài liệu). *Khuyên dùng khi Demo bảo vệ*.
   * **Amazon Nova Lite / Pro**: Lựa chọn tiết kiệm native AWS.
2. Phê duyệt chuyển đổi tầng bóc tách từ Textract sang Bedrock.
3. Chốt phương án cấu hình `BEDROCK_MODEL_ID` ban đầu cho TV5 và TV3.

---

## GIAI ĐOẠN 1: MỞ KHÓA HẠ TẦNG & PHÂN QUYỀN TRÊN TÀI KHOẢN CÁ NHÂN
* **Người thực hiện DUY NHẤT**: **Thành viên 5 (DevOps & Security)**
* **Thời gian dự kiến**: 0.5 ngày
* **Quy định đối với TV1, TV2, TV3, TV4**: **CHƯA ĐƯỢC PHÉP LÀM**. Không gọi API Bedrock hay deploy Lambda để tránh lỗi `AccessDeniedException`.

### Chi tiết công việc của TV5:
- [ ] **1.1. Cài đặt bảo vệ tài chính (AWS Budgets)**:
  - Vào AWS Console $\rightarrow$ **AWS Budgets** $\rightarrow$ Tạo cảnh báo chi phí ngưỡng **$3 USD** và **$5 USD** gửi về email nhóm.
- [ ] **1.2. Kích hoạt Bedrock Model Access**:
  - Chọn Region: **`us-east-1`** (N. Virginia).
  - Vào **Amazon Bedrock** $\rightarrow$ **Model access** $\rightarrow$ Bật quyền cho Claude 3 Haiku, Claude 3.5 Sonnet và Amazon Nova.
- [ ] **1.3. Cập nhật Terraform IAM Role**:
  - Bổ sung quyền `bedrock:InvokeModel` vào IAM Role của Lambda:
    ```json
    {
      "Effect": "Allow",
      "Action": ["bedrock:InvokeModel"],
      "Resource": "*"
    }
    ```
  - Xóa các quyền Textract cũ (`textract:*`) và xóa SNS Topic không còn sử dụng.
- [ ] **1.4. Cấu hình CloudWatch Log Retention**:
  - Đặt `retention_in_days = 7` cho toàn bộ Log Groups của Lambda để tránh phình dung lượng lưu trữ.

> 🚪 **CỔNG NGHIỆM THU GIAI ĐOẠN 1 (EXIT GATE 1)**:
> TV5 kiểm tra trạng thái các model trong Bedrock Console hiển thị **`Access granted`**, tài khoản đã có Budget Alert. Bàn giao biến môi trường Region và IAM Role cho TV3.

---

## GIAI ĐOẠN 2: PHÁT TRIỂN MODULE BÓC TÁCH BEDROCK (VISION-TO-JSON)
* **Người thực hiện DUY NHẤT**: **Thành viên 3 (Document Processing)**
* **Thời gian dự kiến**: 1 – 1.5 ngày
* **Quy định đối với TV1, TV2, TV4**: **CHƯA ĐƯỢC SỬA STATE MACHINE HOẶC GIAO DIỆN**. TV4 chỉ cung cấp schema JSON mẫu nếu TV3 cần.

### Chi tiết công việc của TV3:
- [ ] **2.1. Thiết kế System Prompt & JSON Schema chuẩn tiếng Việt**:
  - Tạo prompt cho **INVOICE**: Trích xuất số hóa đơn, ngày, đơn vị bán, MST, tổng tiền, danh sách hàng hóa.
  - Tạo prompt cho **TRANSCRIPT**: Trích xuất thông tin sinh viên, mã SV, danh sách môn học, số tín chỉ, điểm số, GPA.
  - Đặt tham số suy luận: `temperature = 0.0` (chống ảo giác), `max_tokens = 2048`.
- [ ] **2.2. Viết Lambda Bedrock Extractor**:
  - Đọc trực tiếp bytes ảnh/PDF từ S3 Upload Bucket.
  - Gọi Bedrock qua Boto3 Converse API (`bedrock_runtime.converse`).
  - Hỗ trợ đổi model linh hoạt qua biến môi trường `BEDROCK_MODEL_ID`.
- [ ] **2.3. Bắt lỗi & Ép kiểu dữ liệu (Strict Parsing)**:
  - Loại bỏ markdown backticks (````json ... ````) trước khi `json.loads()`.
  - Tính điểm tin cậy `confidence`: Đủ trường bắt buộc $\rightarrow$ `SUCCEEDED`; thiếu trường hoặc nghi ngờ $\rightarrow$ `NEEDS_REVIEW` kèm `warnings`.
  - Lưu file JSON kết quả vào S3 Processed/Results Bucket.
- [ ] **2.4. Đảm bảo đúng Hợp đồng đầu ra bàn giao cho TV4**:
  ```json
  {
    "status": "SUCCEEDED",
    "s3_result_key": "results/user-id/doc-id.json",
    "extracted": { ... },
    "confidence": 0.95,
    "warnings": []
  }
  ```

> 🚪 **CỔNG NGHIỆM THU GIAI ĐOẠN 2 (EXIT GATE 2)**:
> TV3 chạy kiểm thử unit test thành công với ảnh hóa đơn tiếng Việt thật, xuất ra file JSON đúng 100% tiếng Việt có dấu và đúng hợp đồng.

---

## GIAI ĐOẠN 3: TÍCH HỢP ĐIỀU PHỐI LUỒNG & LƯU TRỮ DỮ LIỆU
* **Người thực hiện DUY NHẤT**: **Thành viên 4 (Data & Orchestration)**
* **Thời gian dự kiến**: 1 ngày
* **Quy định đối với TV1, TV2**: **CHƯA ĐƯỢC GỌI API E2E**. Đợi TV4 kiểm thử xong toàn bộ State Machine.

### Chi tiết công việc của TV4:
- [ ] **3.1. Bảo toàn Single-Table DynamoDB**:
  - Giữ nguyên 1 bảng `Documents` duy nhất (`PK=USER#<id>`, `SK=DOC#<id>`, `GSI-status`, `GSI-type`).
  - Duy trì cơ chế Fencing Token chống race condition khi cập nhật trạng thái `PROCESSING`.
- [ ] **3.2. Cập nhật State Machine (Step Functions)**:
  - Nối output từ Lambda Bedrock của TV3 vào State `EvaluateExtractionResult`.
  - Kiểm tra điều kiện `IsPresent: true` cho các trường `status`, `extracted`, `confidence`, `s3_result_key`.
- [ ] **3.3. Kiểm tra Lambda Thông Báo Email (SES)**:
  - Đảm bảo header và body email cấu hình `Charset='UTF-8'` để hiển thị hoàn hảo tiếng Việt có dấu trên Gmail/Outlook.
  - Bảng HTML tổng kết hiển thị đầy đủ các trường bóc tách tiếng Việt.
- [ ] **3.4. Chạy toàn bộ Test Suite**:
  - Chạy bộ 20 tests TV4 (`tests/tv4/test_orchestration.py`).
  - Đảm bảo toàn bộ 265/265 tests trong repo đều `PASSED`.

> 🚪 **CỔNG NGHIỆM THU GIAI ĐOẠN 3 (EXIT GATE 3)**:
> State Machine chạy thông suốt từ mock input $\rightarrow$ Lambda Bedrock $\rightarrow$ DynamoDB $\rightarrow$ SES. 265 bài test không bị vỡ bất kỳ test nào.

---

## GIAI ĐOẠN 4: HIỂN THỊ GIAO DIỆN & KIỂM THỬ TOÀN TRÌNH (END-TO-END)
* **Người thực hiện chính**: **Thành viên 1 (Frontend)** phối hợp cùng **TV2, TV3, TV4, TV5**
* **Thời gian dự kiến**: 1 ngày

### Chi tiết công việc của TV1:
- [ ] **4.1. Chuẩn hóa Font & Hiển thị tiếng Việt**:
  - Đảm bảo web import font hỗ trợ tiếng Việt đầy đủ (`Inter` hoặc `Roboto`), không bị vỡ dấu.
  - Hiển thị bảng chi tiết hóa đơn/bảng điểm từ JSON trả về của DynamoDB/API Gateway.
- [ ] **4.2. Xử lý trạng thái tài liệu**:
  - Hiển thị badge trực quan: `QUEUED` (xám), `PROCESSING` (xanh dương), `SUCCEEDED` (xanh lá), `NEEDS_REVIEW` (vàng kèm cảnh báo `warnings`), `FAILED` (đỏ).

### Chi tiết công việc của TV2 (Hỗ trợ E2E):
- [ ] **4.3. Kiểm tra upload file tiếng Việt**:
  - Đảm bảo Lambda `validate` decode đúng tên file tiếng Việt có dấu (`urllib.parse.unquote_plus`) trước khi đẩy vào SQS.

### Nghiệm thu toàn dự án (Final Gate):
- [ ] Cả nhóm thực hiện 1 luồng upload thật từ giao diện Web với hóa đơn tiếng Việt thật.
- [ ] Kiểm tra:
  1. File lên S3 Uploads.
  2. Step Functions chạy thành công qua Bedrock trong 2–4 giây.
  3. DynamoDB lưu trữ bản ghi có dấu tiếng Việt nguyên vẹn.
  4. Hộp thư email nhận được bảng thông báo kết quả định dạng HTML.
  5. Chi phí trên AWS Billing hiển thị đúng dự kiến (< $0.05).

---

## MA TRẬN PHÂN QUYỀN & TRÁCH NHIỆM (RACI)

| Hạng mục | Leader | TV5 | TV3 | TV4 | TV2 | TV1 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Phê duyệt Model & Budget | **A** | C | C | C | I | I |
| IAM & Bedrock Access | I | **R/A** | C | C | I | I |
| Prompt & Lambda Bedrock | I | I | **R/A** | C | I | I |
| DynamoDB & Step Functions | I | I | C | **R/A** | C | I |
| S3 Ingest & URL Decode | I | I | I | C | **R/A** | C |
| Web UI & Render Tiếng Việt | I | I | I | C | I | **R/A** |
| End-to-End Demo Test | **A** | R | R | R | R | R |

*(R = Responsible: Người trực tiếp làm | A = Accountable: Người chịu trách nhiệm phê duyệt | C = Consulted: Người phối hợp | I = Informed: Người nhận thông tin)*
