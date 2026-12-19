# Benchmark PaddleOCR tiếng Việt trên CPU

Chạy từ thư mục gốc của repo. Benchmark chạy local trên Linux, sử dụng Python 3.12, font DejaVu Sans và Liberation Sans/Serif. Bộ mẫu, kết quả OCR và dữ liệu đối chiếu nằm dưới `tests/samples/`, đã được Git bỏ qua.

## Cài môi trường và model

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r scripts/ocr_benchmark/requirements.txt
mkdir -p .tools/paddleocr-models
for model in PP-OCRv5_mobile_det latin_PP-OCRv5_mobile_rec; do
  curl -fsSL -o "/tmp/${model}_infer.tar" \
    "https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/${model}_infer.tar"
  tar -xf "/tmp/${model}_infer.tar" -C .tools/paddleocr-models
done
```

Benchmark đọc model đã tải về từ `.tools/paddleocr-models`. Tài liệu và ảnh chỉ được xử lý trên máy local.

## Tạo dữ liệu và đo

```bash
.venv/bin/python scripts/ocr_benchmark/generate.py
.venv/bin/python scripts/ocr_benchmark/benchmark.py --threads 4
```

Bộ mặc định có 48 hóa đơn giả lập (4 mẫu bố cục × 3 mức chất lượng ảnh × 4 tài liệu) với seed `20261216`. Có thể đổi seed, số mẫu mỗi nhóm hoặc đường dẫn font bằng các tùy chọn của script. Mỗi mẫu có một PDF gốc với lớp văn bản, một ảnh để đưa vào OCR, dữ liệu chuẩn hóa, dòng văn bản tham chiếu, các giá trị thực sự in trên trang và tham số biến đổi ảnh. Nhóm `scan` mô phỏng ảnh xám, nghiêng nhẹ, giảm độ phân giải và nén JPEG. Nhóm `degraded` hạ chất lượng thêm. Các mẫu giả lập dùng chữ in, chưa mô phỏng chữ viết tay.

| Tệp hoặc thư mục trong `tests/samples/ocr/benchmark_vi/` | Nội dung |
|---|---|
| `pdf/` | PDF gốc có lớp văn bản |
| `images/` | Ảnh PNG hoặc JPEG làm đầu vào OCR |
| `ground_truth.json` | Tham chiếu và metadata cho từng hóa đơn giả lập |
| `real_ground_truth.json` | Các trường đối chiếu thủ công trên hai PDF scan ở thư mục `../F2/` |
| `results.json` | Kết quả tổng hợp, văn bản, tọa độ, độ tin cậy và thời gian theo từng tài liệu |
| `report.md` | Báo cáo của lần benchmark đã lưu |
| `environment.txt` | Danh sách phiên bản gói từ lần chạy đã lưu |

Có thể chạy nhanh với `--limit 1`. Kết quả lần chạy thử lưu thành `smoke_result.json`. Nếu không có `real_ground_truth.json`, script chỉ đo mẫu giả lập.

Cấu hình mặc định dùng 4 luồng CPU với oneDNN. Có thể thêm `--no-mkldnn` để chạy trên máy gặp lỗi với oneDNN. Ghi lại cấu hình mỗi lần đo khi so sánh thời gian.

## Cách đọc kết quả

- **CER/WER** là số thao tác thêm, xóa và thay thế chia cho số ký tự hoặc từ trong bản tham chiếu. Hai phép đo dùng văn bản theo thứ tự OCR trả về sau khi chuẩn hóa Unicode và khoảng trắng. Lỗi thứ tự đọc ở bảng ảnh hưởng đến điểm.
- **Tỷ lệ tìm thấy giá trị trường** đo giá trị in có xuất hiện nguyên vẹn trong chuỗi OCR hay không, sau khi bỏ qua khác biệt hoa thường và khoảng trắng liên tiếp. Phép đo chưa đánh giá việc ghép nhãn và trường dữ liệu của parser hóa đơn, vốn thuộc mục P0.5.
- **Thời gian suy luận** tính riêng cho từng tài liệu sau lượt làm nóng, gồm cả detection và recognition. Thời gian đọc/raster hóa đầu vào, thời gian nạp PaddleOCR và lượt suy luận đầu lưu riêng.
- **Peak RSS** đo toàn tiến trình Python, bao gồm runtime, model, xử lý ảnh và việc giữ kết quả trong bộ nhớ. Số này phụ thuộc máy và cấu hình benchmark.
- Hai scan có chữ viết tay được chấm riêng trên các trường có đối chiếu. Chưa có bản chép toàn trang để tính CER/WER cho nhóm này.

## So sánh P0.4.1–P0.4.6

Dùng bộ 48 ảnh đã sinh, hai PDF trong `real_ground_truth.json` và ảnh F2_04 trong `hard_case.json`. Các file tham chiếu riêng nằm ở thư mục dữ liệu local. Nhóm ca khó chỉ chấm tiêu đề in vì số viết tay chưa được xác nhận. Không gộp nhóm này vào tỷ lệ đọc chữ viết tay.

Sau bước cài PP-OCRv5 ở trên, dùng Python 3.12 và Tesseract 5 (CLI). Các lệnh sau cài phần suy luận VietOCR, bỏ qua các gói huấn luyện và giữ Pillow của bộ sinh ảnh. Do VietOCR khai báo cả các gói huấn luyện và ghim phiên bản cũ, `pip check` có thể báo phụ thuộc thiếu hoặc khác phiên bản. Các phiên bản đã đo nằm trong `comparison/environment.txt`.

```bash
.venv/bin/python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.6.0 torchvision==0.21.0
.venv/bin/python -m pip install einops==0.8.2 gdown==7.0.0
.venv/bin/python -m pip install --no-deps vietocr==0.3.13
mkdir -p .tools/vi
for config in base vgg-seq2seq vgg-transformer; do
  curl -fsSL "https://vocr.vn/data/vietocr/config/$config.yml" -o ".tools/vi/$config.yml"
done
for model in vgg_seq2seq vgg_transformer; do
  curl -fsSL "https://vocr.vn/data/vietocr/$model.pth" -o ".tools/vi/$model.pth"
done
curl -fsSL https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/vie.traineddata -o .tools/vi/vie.traineddata
sha256sum -c tests/samples/ocr/benchmark_vi/comparison/model-sha256.txt
for engine in paddle seq2seq transformer tesseract; do
  .venv/bin/python scripts/ocr_benchmark/compare.py "$engine"
  .venv/bin/python scripts/ocr_benchmark/compare.py "$engine" --prep
done
```

Mỗi lần chạy ghi một JSON vào `tests/samples/ocr/benchmark_vi/comparison/`. Cấu hình `--prep` chuyển ảnh sang xám, dò góc nghiêng trong khoảng ±5° bằng tổng điểm ảnh theo hàng, chỉnh nghiêng và tăng tương phản cục bộ bằng CLAHE. Ảnh hẹp dưới 650 pixel được phóng gấp đôi. Kết quả tọa độ thuộc ảnh sau biến đổi. Mỗi lần đo dùng một tiến trình riêng, làm nóng bằng trang đầu. Thời gian bao gồm tiền xử lý khi bật và suy luận trên ảnh đã nạp. Tesseract dùng `vie` và `--psm 6`, tính cả thời gian mã hóa PNG và khởi chạy CLI từng trang. Với Tesseract, đọc riêng RSS của tiến trình Python và tiến trình con. Các phép đo trang dùng bốn luồng CPU cho mỗi engine.

Sau tám lượt, chạy `.venv/bin/python scripts/ocr_benchmark/comparison_report.py` để kiểm tra mã băm đáp án, chấm lại từng trang và tạo `comparison/report.md`. File `comparison/review.json` ghi các khoản tiền đọc thủ công để kiểm tra tổng F2_03 và F2_05. Báo cáo dùng tỷ lệ khớp nguyên văn như lần đầu, kể cả khi khác biệt chỉ nằm ở dấu phân cách hàng nghìn.

## Chấm parser hóa đơn tiếng Việt (P0.5)

Chạy từ thư mục gốc sau khi chuẩn bị model, dữ liệu và đáp án của P0.4. Lệnh đầu lưu
thêm điểm tin cậy của từng dòng OCR vào thư mục riêng. Có thể chạy lại lệnh thứ hai
sau khi thay đổi parser để dùng lại kết quả OCR.

```bash
.venv/bin/python scripts/ocr_benchmark/compare.py transformer --prep --output tests/samples/ocr/benchmark_vi/parser
.venv/bin/python -m scripts.ocr_benchmark.evaluate_parser
```

Kết quả nằm ở `tests/samples/ocr/benchmark_vi/parser/{report.md,parsed.json}`.
Ngày số trong mẫu giả lập dùng DMY. Mẫu viết tay được gắn cờ thủ công.

## Benchmark trước/sau tối ưu

Chuẩn bị model như các bước trên. Từ gốc repo, giữ image của bản gốc với tag
`idp-vi-ocr:before`. Nếu chưa có image gốc, build từ mã nguồn trước tối ưu.

```bash
docker build --platform linux/amd64 --provenance=false \
  -f lambdas/vi_ocr/Dockerfile -t idp-vi-ocr:before .
```

Sinh bộ mẫu một lần rồi dùng cùng các tệp đó cho cả hai image. Chạy lệnh build
`idp-vi-ocr:after` sau khi đã áp dụng thay đổi tối ưu.

```bash
corpus="$PWD/tests/samples/ocr/benchmark_vi"
.venv/bin/python scripts/ocr_benchmark/generate.py --seed 20261216 --per-group 1 --output "$corpus"
mkdir -p "$corpus/runs"

docker run --rm --network none --read-only --user "$(id -u):$(id -g)" \
  --tmpfs /tmp:rw,size=512m --cpus 2 --memory 4g \
  -e "IMAGE_DIGEST=$(docker image inspect --format '{{.Id}}' idp-vi-ocr:before)" \
  -v "$PWD/scripts/ocr_benchmark/container_smoke.py:/smoke.py:ro" \
  -v "$corpus:/samples:ro" -v "$corpus/runs:/runs" \
  --entrypoint python idp-vi-ocr:before /smoke.py /samples --repeats 3 --output /runs/before.json

docker build --platform linux/amd64 --provenance=false \
  -f lambdas/vi_ocr/Dockerfile -t idp-vi-ocr:after .

docker run --rm --network none --read-only --user "$(id -u):$(id -g)" \
  --tmpfs /tmp:rw,size=512m --cpus 2 --memory 4g \
  -e "IMAGE_DIGEST=$(docker image inspect --format '{{.Id}}' idp-vi-ocr:after)" \
  -v "$PWD/scripts/ocr_benchmark/container_smoke.py:/smoke.py:ro" \
  -v "$corpus:/samples:ro" -v "$corpus/runs:/runs" \
  --entrypoint python idp-vi-ocr:after /smoke.py /samples --repeats 3 --output /runs/after.json

.venv/bin/python scripts/ocr_benchmark/comparison_report.py \
  --before "$corpus/runs/before.json" --after "$corpus/runs/after.json"
```

`container_smoke.py` tự khởi động tiến trình Python mới cho lượt đầu của từng
mẫu. Các lượt `--repeats` dùng cùng byte đầu vào trong tiến trình đó. Bản ghi
lưu SHA-256 của dữ liệu thực sự gửi vào OCR, kể cả PDF được bọc từ ảnh scan,
cùng với ID image, số CPU, phiên bản Python và cấu hình luồng OMP/MKL.

Script dùng số đo từng giai đoạn của Lambda khi có. Với image cũ, script đo
thời gian import handler và engine, thời gian khởi tạo reader (gồm import
phụ thuộc trong hàm này), và phần còn lại của lượt đọc. Để so sánh hai image,
Cold dùng tổng thời gian import handler và lượt đọc đầu theo đồng hồ. Warm
dùng trung vị thời gian các lượt đọc lặp của từng mẫu. Dòng Median lấy trung
vị theo mẫu, và delta được tính bằng số sau trừ số trước.

Có thể chấm lại parser trên các trang OCR đã lưu.

```bash
.venv/bin/python -m scripts.ocr_benchmark.evaluate_parser \
  --run "$corpus/runs/after.json" --manifest "$corpus/ground_truth.json"
```

AUTO suy luận thứ tự ngày từ văn bản OCR theo chính sách của Lambda. Cột
Known DMY dùng thứ tự đã biết của bộ mẫu giả lập. Mẫu có cờ `expected_review`
hoặc `handwritten`, ngày in cần xác nhận theo tham chiếu, và PDF đọc lớp chữ
được báo cáo riêng. Mẫu số từng trường gồm các mẫu có đáp án được in. Mẫu số
khớp đồng thời chỉ gồm mẫu có đáp án cho cả ba trường.
