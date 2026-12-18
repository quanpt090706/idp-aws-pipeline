FROM public.ecr.aws/lambda/python:3.12
ENV HOME=/tmp PADDLE_PDX_CACHE_HOME=/tmp/paddlex PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True \
    HF_HUB_OFFLINE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=2 \
    PYTHONDONTWRITEBYTECODE=1
RUN dnf install -y libgomp && dnf clean all
COPY lambdas/vi_ocr/requirements.txt /tmp/ocr-requirements.txt
# Inference-only dependency lock, excluding VietOCR training packages.
RUN pip install --no-deps --no-compile --no-cache-dir --retries 3 -r /tmp/ocr-requirements.txt
# PaddleX 3.4.3 checks the distribution name, even when cv2 itself imports.
# Use the matching headless package for its OpenCV version check on Lambda.
RUN sed -i 's/^    version = get_dep_version(dep)$/    version = get_dep_version("opencv-contrib-python-headless" if dep == "opencv-contrib-python" else dep)/' \
    /var/lang/lib/python3.12/site-packages/paddlex/utils/deps.py
COPY .tools/paddleocr-models/PP-OCRv5_mobile_det_infer/ .tools/paddleocr-models/PP-OCRv5_mobile_det_infer/
COPY .tools/vi/ .tools/vi/
COPY lambdas/vi_ocr/models.sha256 .
RUN sha256sum -c models.sha256
COPY lambdas/parse/ lambdas/parse/
COPY lambdas/vi_ocr/*.py lambdas/vi_ocr/
ENV OMP_NUM_THREADS=1
RUN python -c "from lambdas.vi_ocr.handler import lambda_handler"
CMD ["lambdas.vi_ocr.handler.lambda_handler"]
