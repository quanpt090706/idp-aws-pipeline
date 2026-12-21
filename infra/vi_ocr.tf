# Bootstrap ECR first. A null digest keeps the existing Textract-only workflow.
variable "vi_ocr_image_digest" {
  type        = string
  default     = null
  description = "Digest sha256 của image OCR đã đẩy lên ECR. Để null khi chưa có image."
  validation {
    condition     = var.vi_ocr_image_digest == null || can(regex("^sha256:[a-f0-9]{64}$", var.vi_ocr_image_digest))
    error_message = "Cần digest sha256 đầy đủ của image."
  }
}

variable "vi_ocr_memory_mb" {
  type        = number
  default     = 3008
  description = "Bộ nhớ Lambda OCR tiếng Việt (MB). CPU tăng theo bộ nhớ; đổi giá trị này khi benchmark lần chạy lạnh."
  validation {
    condition     = var.vi_ocr_memory_mb >= 2048 && var.vi_ocr_memory_mb <= 10240
    error_message = "vi_ocr_memory_mb phải trong khoảng 2048 đến 10240."
  }
}

resource "aws_ecr_repository" "vi_ocr" {
  name                 = "${local.name_prefix}-vi-ocr"
  image_tag_mutability = "IMMUTABLE"
}

output "vi_ocr_repository_url" {
  value = aws_ecr_repository.vi_ocr.repository_url
}

resource "aws_lambda_function" "vi_ocr" {
  depends_on    = [aws_iam_role_policy.backend, aws_iam_role_policy_attachment.lambda_xray]
  count         = var.vi_ocr_image_digest == null ? 0 : 1
  function_name = "${local.name_prefix}-vi-ocr"
  package_type  = "Image"
  image_uri     = "${aws_ecr_repository.vi_ocr.repository_url}@${var.vi_ocr_image_digest}"
  architectures = ["x86_64"]
  role          = var.use_lab_role ? var.lab_role_arn : aws_iam_role.backend["vi-ocr"].arn
  memory_size   = var.vi_ocr_memory_mb
  timeout       = 300

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.lambda["vi-ocr"].name
  }

  tracing_config {
    mode = var.enable_xray ? "Active" : "PassThrough"
  }

  environment {
    variables = {
      DOCUMENTS_TABLE      = aws_dynamodb_table.documents.name
      UPLOAD_BUCKET        = aws_s3_bucket.upload.id
      S3_RESULTS_BUCKET    = aws_s3_bucket.results.id
      CONFIDENCE_THRESHOLD = tostring(var.confidence_threshold)
    }
  }
}
