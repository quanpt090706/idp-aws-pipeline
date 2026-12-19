# Kết quả benchmark OCR trước và sau tối ưu (19/12/2026)

So sánh `lambdas/vi_ocr` ở commit `60d4043` (trước) và `7544c17` (sau). Hai image build trên cùng máy, cùng model
(khớp `models.sha256`), chạy bằng Docker với `--cpus 2 --memory 3008m --network none`.
Máy đo dùng CPU Intel i7-13620H, Docker Desktop trên Windows 11. Đây là số đo tại máy, chưa phải số đo trên Lambda.

Bộ mẫu là 48 hóa đơn giả lập do `generate.py --seed 20261216` sinh (4 bố cục × 3 mức chất lượng × 4 tài liệu).

## Thời gian

Chạy một vòng bỏ đi để làm ấm cache đĩa, rồi đo theo thứ tự trước, sau, sau, trước. Mỗi mẫu có một tiến trình mới
cho lần đọc đầu và ba lần đọc lặp. Cột lần đầu là trung bình của hai vòng, cột lần sau là trung vị của sáu lần đọc.

| Mẫu | Lần đầu, trước | Lần đầu, sau | Thay đổi | Lần sau, trước | Lần sau, sau |
|---|---:|---:|---:|---:|---:|
| `retail-clean-013` (PDF scan) | 11 136 ms | 6 213 ms | −44% | 2 177 ms | 2 127 ms |
| `receipt-clean-037` (ảnh) | 10 926 ms | 5 852 ms | −46% | 2 114 ms | 2 058 ms |

Ở bản sau, lần đầu của PDF scan gồm khoảng 2,1 giây import thư viện, 1,7 giây dựng model và 2,3 giây nhận dạng.
Ở bản trước, phần dựng model đo được khoảng 8,2 giây vì gộp cả import torch và paddle, nên chỉ so tổng, không so từng
giai đoạn giữa hai bản. Bản sau khác bản trước ở bytecode biên dịch sẵn và biến `OMP_NUM_THREADS`; chưa đo riêng từng thay đổi.

## Độ chính xác trên 48 ảnh

Chữ OCR của hai bản trùng nhau ở cả 48 ảnh, nên các số dưới đây như nhau cho bản trước và bản sau.

| Trường | AUTO | Biết trước ngày dạng DMY |
|---|---:|---:|
| Nhà cung cấp | 46/48 | 46/48 |
| Ngày hóa đơn | 41/48 | 48/48 |
| Tổng tiền | 47/48 | 47/48 |

Không có mẫu nào sai trường mà vẫn ở trạng thái `SUCCEEDED`. Bảy ngày không khớp ở chế độ AUTO được chuyển sang
`NEEDS_REVIEW`. Sai nhà cung cấp hoặc tổng tiền chỉ gặp ở nhóm ảnh `degraded` (`receipt-degraded-045`, `-046`).
Bộ mẫu là chữ in giả lập và từng được dùng để phát triển parser, nên chưa đại diện cho hóa đơn thật hay chữ viết tay.

## Tiếng Anh

Textract đọc tài liệu tiếng Anh nên image này chỉ quyết định hướng đi. Thử ba hóa đơn tiếng Anh, mỗi hóa đơn ở dạng PDF
và ảnh. Bản sau chuyển cả 6 tệp sang Textract. Bản trước chuyển đúng 4 tệp; hóa đơn gửi tới `HOA DON Trading Ltd`
bị nhận là song ngữ và đi vào nhánh tiếng Việt.

## Số liệu từ Lambda thật

Các dòng REPORT của `idp-dev-vi-ocr` (3008 MB), đọc từ CloudWatch ngày 19/12/2026. Image này được deploy ngày 18/12,
trước khi có các tối ưu ở trên; chưa đối chiếu digest với commit cụ thể.

| Lượt | Init | Duration | Billed |
|---|---:|---:|---:|
| Khởi động lạnh, lượt gọi đầu tiên trong log | 7,9 s | 170,7 s | 178,7 s |
| Khởi động lạnh lần sau | 1,6 s | 25,0 s | 26,6 s |
| Các lượt nóng | không có | 0,1 đến 19,7 s | 0,1 đến 19,7 s |

Các lượt dùng tài liệu khác nhau nên không so trực tiếp được. Chênh lệch giữa hai lần lạnh gợi ý phần lớn 179 giây đến
từ việc Lambda tải image lần đầu sau khi deploy, không phải từ bước nhận dạng. Muốn khẳng định cần deploy image mới
rồi gọi cùng một tài liệu ở cả hai lần. Bản sau chưa được deploy lên AWS.
