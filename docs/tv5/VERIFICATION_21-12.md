# Bàn giao kết quả kiểm chứng AWS dev ngày 21/12/2026

Mốc mã nguồn [d6a4030](https://github.com/quanpt090706/idp-aws-pipeline/commit/d6a403081f9c706c27d3a66d8fa4fe7071d07931) · Singapore · Giờ Việt Nam UTC+7. Tệp CSV dùng UTC. Kết quả này bổ sung cho [đợt thử tải ngày 20/12](LOAD_REPORT.md).

## P0–P1. Review, tích hợp và triển khai

- [PR #12 của Hoàng](https://github.com/quanpt090706/idp-aws-pipeline/pull/12) bổ sung [biên bản nghiệm thu](../tv4/HANDOFF.md), gồm hai ca tiếng Anh và các ca xác nhận. Phần đề xuất Bedrock chưa được triển khai.
- [PR #13 của Khoa](https://github.com/quanpt090706/idp-aws-pipeline/pull/13) cập nhật parser, hỗ trợ ngày dạng 08-Mar-2013, GBP, nhãn song ngữ, cách lấy số hóa đơn và điểm môn. Mã OCR local tách khỏi chế độ live. Kiểm tra giao diện live vẫn cần token và API trả HTTP 401 khi thiếu xác thực. Quy tắc xử lý ngày mơ hồ trong inspection.py vẫn giữ nguyên.
- Main được cập nhật fast-forward từ 90aafa3. Giữ nguyên phần TV5 chưa commit. GitHub có 4/4 kiểm tra đạt. Local đạt 642 kiểm thử Python cùng 29 subtest, hai tệp kiểm thử frontend và 11 + 5 kiểm thử Terraform mock.
- Build từ đầu phải tải lại các thư viện lớn trong khi phân vùng containerd còn ít chỗ. Nhóm chủ động dừng lần build này, dùng image dev cũ có digest trùng cấu hình. Tệp khóa thư viện và checksum mô hình không đổi. Chép mã Parse và vi-ocr của d6a4030, xác minh 6 checksum, biên dịch lại toàn bộ mã Lambda và kiểm tra import. Digest image mới là `sha256:211d67c4601a954056dd24ee6a6deac87ad1ece4b9793f4d629e89c8a3163cb8`.
- Terraform cập nhật tại chỗ Parse và vi-ocr, không tạo hoặc xóa tài nguyên. Sau triển khai, kiểm tra mã băm gói Lambda, cấu hình bộ nhớ, quyền Notification, hai nhánh email, chỉ mục DynamoDB và 9 tệp CloudFront. Bốn tệp web thay đổi gồm api.js, app.js, format.js và styles.css.

## P2. Đối chứng ngày tháng cho TV3, mục 4.3.3

Dùng 16 JPEG giả lập nhóm scan đã dùng trong phép đo trước. Chạy lại ảnh bằng chính image mới trong Docker ngoại tuyến, 2 CPU và 3.008 MiB. Mỗi ảnh chỉ chạy nhận dạng một lần. Parser xử lý lại cùng dữ liệu với năm gợi ý. MATCH lấy thứ tự in từ đáp án, vẫn đi qua luồng gợi ý thông thường. 80 dòng dưới đây chỉ đại diện cho 16 mẫu độc lập.

| Gợi ý | Ngày khớp | Mơ hồ | Mâu thuẫn | Tự điền sai |
|---|---:|---:|---:|---:|
| AUTO | 11 | 5 | 0 | 0 |
| DMY | 8 | 5 | 3 | 0 |
| MDY | 2 | 5 | 9 | 0 |
| YMD | 5 | 0 | 11 | 0 |
| MATCH | 11 | 5 | 0 | 0 |

[Chi tiết theo mẫu](verification/dates.csv). Kiểm tra sơ bộ tìm thấy dãy chữ số của ngày in trong chuỗi OCR đã bỏ ký tự ngoài chữ số ở 16/16 ảnh. Phép kiểm tra này không đánh giá vị trí hay dấu phân cách. Năm ngày như 10/01/2024 có hai cách hiểu hợp lệ. Khi không đủ bằng chứng, hàm resolve_invoice_date để trống trường và yêu cầu xác nhận. Ba mẫu năm đứng đầu bị loại khi ép DMY và khớp khi để AUTO.

**Khuyến nghị cho Khoa.** Dùng AUTO khi đo bộ dữ liệu trộn định dạng. Báo cáo riêng tỷ lệ ngày khớp, tỷ lệ chuyển kiểm tra và số ngày sai được tự động chấp nhận. Giữ cơ chế xác nhận cho năm ngày mơ hồ. Chưa có cơ sở thay mô hình chỉ từ kết quả 67/160 lượt ngày trước. Tỷ lệ theo 16 mẫu riêng biệt từ 50% lên 68,75% khi đổi DMY sang AUTO trên cùng phiên bản. Không quy chênh lệch này cho nâng cấp mã.

## P3. Hai mươi trang Textract thật cho TV3 và TV4

**Cửa sổ đo:** 02:52:54–02:56:30 ngày 21/12/2026 giờ Việt Nam, tức 19:52:54–19:56:30 ngày 20/12 UTC. Chọn khoảng 02:50–03:00 khi chụp ảnh. Mỗi loại có 5 PDF có lớp chữ và 5 PDF được kết xuất thành ảnh rồi đóng lại thành PDF, một trang mỗi tệp. Các mẫu là dữ liệu giả lập tiếng Anh, không dùng tài liệu sinh viên thật.

| Chỉ số | Hóa đơn | Bảng điểm |
|---|---:|---:|
| Trang đã đối chiếu JSON gốc trên S3 | 10 | 10 |
| Hoàn tất và khớp các trường đã chấm | 10/10 | 10/10 |
| Thời gian trung bình từ POST đến thấy trạng thái cuối | 18,774 s | 12,567 s |
| p95 cùng phép đo | 31,997 s | 16,601 s |
| Trung bình trong Step Functions | 12,553 s | 6,679 s |
| Trung bình từ bước chờ Textract đến khi đánh giá kết quả | 5,454 s | 6,491 s |
| Trung bình từ POST, chỉ PDF có chữ | 14,829 s | 13,173 s |
| Trung bình từ POST, chỉ PDF dạng quét | 22,719 s | 11,961 s |

[Chi tiết hóa đơn](verification/invoice.csv) · [Chi tiết bảng điểm](verification/transcript.csv) · [Đáp án](verification/truth.json) · [Số liệu CloudWatch](verification/usage.json)

- Hóa đơn so khớp số hóa đơn, nhà cung cấp, ngày chuẩn ISO, tiền tệ và tổng tiền. Bộ mẫu có ngày tháng dạng số, chữ, ISO và hai hóa đơn GBP. Đối chiếu cả chuỗi và giá trị tiền, không chấm độ chính xác từng dòng hàng.
- Bảng điểm so khớp mã sinh viên, tên, GPA, số môn và bảng 30 dòng môn theo mã, tên, tín chỉ, điểm. Chuỗi được chuẩn hóa Unicode, chữ hoa thường và khoảng trắng. Không chấm tên trường và năm học.
- Từng loại chỉ có một bố cục cơ sở và các biến thể. Không suy rộng kết quả 20/20 sang hóa đơn thật, ảnh chụp xiên, tài liệu nhiều trang hoặc mẫu viết tay. Bài này không thay thế kiểm thử riêng hai tệp gốc ENV10 và 00000790.
- Đồng thời tối đa 2 tác vụ từ máy đo. Thời gian đầu cuối gồm tạo bản ghi, tải S3 và thời gian chờ giữa các lần đọc DynamoDB cách nhau 1,5 giây cộng thời gian mạng. p95 dùng hạng làm tròn lên, với 10 mẫu bằng giá trị lớn nhất. Thời gian chờ callback gồm Lambda Start Job, Textract, SNS và Parse. Không coi đây là thời gian máy chủ Textract thuần túy.
- Cả 10 hóa đơn đều qua vi-ocr trước Textract. Chênh lệch thời gian xử lý ảnh quét và PDF có chữ ở nhánh hóa đơn cho thấy nên đo riêng bước kiểm tra ngôn ngữ khi tối ưu. Chưa có đủ dữ liệu để kết luận nguyên nhân duy nhất hay bỏ qua bước này với mọi tệp tiếng Anh.
- Dùng Cognito tạm và API thật. Tạm kiểm tra mã tài khoản thử ngay trước hai bước gửi email để bỏ qua SES cho đúng tài khoản đó, giữ đích gửi của các tài khoản khác. Không thay đổi quyền IAM hoặc người nhận. Workflow gốc đã khôi phục nguyên văn, tài khoản tạm đã xóa, Terraform plan cuối trả 0. Giữ bản ghi và tài liệu giả lập đã xử lý để đối chiếu. Bài này chưa kiểm tra việc thư đến hộp thư.
- Đã đối chiếu lịch sử Step Functions và JSON S3 với DynamoDB, không dùng riêng trạng thái SUCCEEDED để tính độ chính xác. CloudWatch cập nhật có độ trễ, lần đọc lại đủ 10 StartExpenseAnalysis, 10 GetExpenseAnalysis, 10 StartDocumentAnalysis và 10 GetDocumentAnalysis. Lệnh Get đọc kết quả, không cộng thêm một lượt phân tích trang.

## P4. Chi phí cho TV5, mục 4.4

| Dịch vụ | Căn cứ đo | Giá trị theo đơn giá, USD |
|---|---|---:|
| Textract Expense Analysis | 10 trang × 0,01 | 0,1000 |
| Textract Document Analysis | 10 trang × (0,015 TABLES + 0,05 FORMS) | 0,6500 |
| Lambda | 109 REPORT, theo thời gian tính phí và bộ nhớ từng lượt | 0,0036 |
| Step Functions Standard | 160 trạng thái × 0,000025 | 0,0040 |
| Tổng ba dịch vụ trước ưu đãi | Không gồm giám sát, lưu trữ, API, hàng đợi và truyền dữ liệu | **0,7576** |

[Đơn giá Singapore](measurements/prices.csv) · [Lambda theo từng hàm](verification/lambda.csv) · [Cách AWS tính phí Textract](https://aws.amazon.com/textract/pricing/)

Truy vấn Cost Explorer lúc 02:56:49 ngày 21/12 giờ Việt Nam cho kỳ 01–20/12 theo UTC, toàn tài khoản. Usage 0,0112017607 USD, Credit −0,0112020461 USD. Tổng làm tròn 0,00 USD. Lambda và Textract cùng hiển thị Usage 0 USD tại thời điểm truy vấn. AWS trả Estimated=true, số liệu vẫn như lần đối chiếu trước. Không thể kết luận các trang này được miễn phí hoặc đã trừ credit. AWS có thể [cập nhật chi phí chậm hơn dữ liệu sử dụng](https://docs.aws.amazon.com/cost-management/latest/userguide/ce-what-is.html). Một lần [truy vấn API Cost Explorer](https://aws.amazon.com/aws-cost-management/aws-cost-explorer/pricing/) có giá 0,01 USD trên chế độ xem thanh toán chính, tách khỏi chi phí xử lý.

Để kiểm tra lại sau khi dữ liệu cập nhật, mở Billing → Cost Explorer, chọn ngày **20/12 theo UTC**, lọc Amazon Textract, nhóm theo Usage type và xem riêng Credit. Đối chiếu với kỳ tháng 12, tránh gán mọi chi phí trong ngày cho đợt thử. Tại CloudWatch → Metrics → Textract, chọn SuccessfulRequestCount, thống kê Sum theo Operation. Trong Step Functions → idp-dev-pipeline-orchestrator → Executions, mở một mẫu mỗi loại, chụp bước WaitForTextract và thời gian. Che ARN, tài khoản, task token và các định danh.

## P5. Bàn giao và tái lập

| Người nhận | Dữ liệu sử dụng |
|---|---|
| Khoa, TV3 | Mục 4.1 và 4.3. Dùng dates.csv cho bài đối chứng, invoice.csv và transcript.csv cho hiệu suất, độ chính xác. Tách kết quả Docker khỏi AWS. |
| Hoàng, TV4 | Mục 4.2. Có 20 workflow hoàn tất qua Textract thật. Dùng biên bản TV4 riêng cho SES. |
| Thạch, TV2 | Mục 4.6. Các ca retry và DLQ ở báo cáo ngày 20/12. Không sử dụng đợt mới này làm bằng chứng về lỗi và phục hồi. |
| Long, TV1 | Mục 4.5. Đã kiểm tra API thiếu token trả 401. Kiểm tra truy cập chéo vẫn là ca riêng. |
| Quân, TV5 | Mục 3.12 và 4.4 trong TV5_Quan_21-12.docx. Chỉ báo cáo 0,75 USD là giá trị 20 trang theo đơn giá. |

Lệnh chạy tại thư mục gốc trên máy đo. Phần Git dùng fast-forward sau khi lưu thay đổi riêng. Docker dùng đúng image đã kiểm tra, không cần kết nối mạng khi đối chứng ngày. Các công cụ triển khai cục bộ và kế hoạch Terraform nằm trong build/dec21 hoặc infra, không gửi kèm vì có thể chứa cấu hình tài khoản.

```bash
git fetch origin main khoa/tv3 hoang/tv4
git diff --stat 90aafa3 d6a4030
.venv/bin/python -m pytest -q
npm --prefix frontend test
terraform -chdir=infra validate
terraform -chdir=infra test
terraform -chdir=infra/tv2-dev test

# Image tại máy đo. Máy mới dùng Dockerfile chính với --target lambda.
docker run --rm --network none --cpus=2 --memory=3008m \
  -e PYTHONPATH=/var/task -e AWS_DEFAULT_REGION=ap-southeast-1 \
  -e AWS_EC2_METADATA_DISABLED=true \
  -v "$PWD/scripts/tv5_dates.py:/tmp/dates.py:ro" \
  -v "$PWD/tests/samples/ocr/benchmark_vi:/fixtures:ro" \
  --entrypoint python idp-vi-ocr:tv5-dec21 /tmp/dates.py /fixtures

# Tạo bộ mẫu và đáp án trên máy riêng, không gọi AWS.
.venv/bin/python scripts/tv5_english_samples.py
# Dòng sau GHI AWS, thay đổi workflow tạm thời và tính phí.
# Không chạy lại để xem kết quả. Chỉ dùng trong đợt mới đã duyệt.
PYTHONPATH=build/p13.HkwdQoiI/deps .venv/bin/python scripts/tv5_english.py --confirm-20-pages
# Chỉ đọc AWS, cần build/dec21/submitted.json riêng trên máy đo.
.venv/bin/python scripts/tv5_english_results.py
.venv/bin/python scripts/tv5_english_cost.py
terraform -chdir=infra plan -detailed-exitcode
```

Các lệnh dùng profile idp-dev trong script và Python 3.12 có boto3, requests, pycognito, PyMuPDF. Tùy chọn --one-billing-query thực hiện thêm một truy vấn tính phí, chỉ dùng một lần. Tệp submitted.json ngăn nộp lặp. Khi đợt chạy bị ngắt, kiểm tra tài liệu đã gửi, lịch sử workflow và checkpoint theo [hướng dẫn phục hồi](LOAD_REPORT.md) trước khi chạy thêm.
