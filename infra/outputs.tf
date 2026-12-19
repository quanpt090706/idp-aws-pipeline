################################################################################
# THÔNG TIN ĐẦU RA (OUTPUTS BÀN GIAO CHO NHÓM)
#
# Cung cấp chính xác ARN, Name, URL của các tài nguyên AWS đã tạo
# để TV1, TV2, TV3, TV4 cấu hình code local và kết nối hệ thống.
################################################################################

output "aws_region" {
  description = "Region mà toàn bộ hệ thống đang hoạt động"
  value       = var.aws_region
}

output "project_prefix" {
  description = "Tiền tố đặt tên chuẩn cho toàn dự án"
  value       = local.name_prefix
}

# --- 1. Storage (S3) ---
output "s3_upload_bucket_name" {
  description = "Tên S3 Upload Bucket"
  value       = aws_s3_bucket.upload.id
}

output "s3_upload_bucket_arn" {
  description = "ARN của S3 Upload Bucket"
  value       = aws_s3_bucket.upload.arn
}

output "s3_results_bucket_name" {
  description = "Tên S3 Results Bucket (lưu raw JSON Textract)"
  value       = aws_s3_bucket.results.id
}

output "s3_results_bucket_arn" {
  description = "ARN của S3 Results Bucket"
  value       = aws_s3_bucket.results.arn
}

# --- 2. Ingestion & Queue (SQS) ---
output "sqs_processing_queue_name" {
  description = "Tên hàng đợi xử lý chính"
  value       = aws_sqs_queue.processing.name
}

output "sqs_processing_queue_url" {
  description = "URL hàng đợi xử lý chính"
  value       = aws_sqs_queue.processing.url
}

output "sqs_processing_queue_arn" {
  description = "ARN hàng đợi xử lý chính"
  value       = aws_sqs_queue.processing.arn
}

output "sqs_dlq_name" {
  description = "Tên Dead Letter Queue"
  value       = aws_sqs_queue.ingestion_dlq.name
}

output "sqs_dlq_url" {
  description = "URL Dead Letter Queue"
  value       = aws_sqs_queue.ingestion_dlq.url
}

output "sqs_dlq_arn" {
  description = "ARN Dead Letter Queue"
  value       = aws_sqs_queue.ingestion_dlq.arn
}

output "sqs_validate_failures_name" {
  description = "Tên hàng đợi lưu sự kiện Validate lỗi"
  value       = aws_sqs_queue.validate_failures.name
}

output "sqs_validate_failures_url" {
  description = "URL hàng đợi lưu sự kiện Validate lỗi"
  value       = aws_sqs_queue.validate_failures.url
}

output "sqs_validate_failures_arn" {
  description = "ARN hàng đợi lưu sự kiện Validate lỗi"
  value       = aws_sqs_queue.validate_failures.arn
}

# --- 3. Data Layer (DynamoDB) ---
output "dynamodb_documents_table_name" {
  description = "Tên bảng DynamoDB chính lưu tài liệu đã bóc tách"
  value       = aws_dynamodb_table.documents.name
}

output "dynamodb_documents_table_arn" {
  description = "ARN của bảng DynamoDB documents"
  value       = aws_dynamodb_table.documents.arn
}

output "dynamodb_job_callbacks_table_name" {
  description = "Tên bảng DynamoDB quản lý Job Callbacks"
  value       = aws_dynamodb_table.job_callbacks.name
}

output "dynamodb_job_callbacks_table_arn" {
  description = "ARN của bảng DynamoDB job-callbacks"
  value       = aws_dynamodb_table.job_callbacks.arn
}

# --- 4. Notification (SNS) ---
output "sns_textract_topic_name" {
  description = "Tên SNS Topic nhận callback khi Textract hoàn tất"
  value       = aws_sns_topic.textract_complete.name
}

output "sns_textract_topic_arn" {
  description = "ARN của SNS Topic Textract"
  value       = aws_sns_topic.textract_complete.arn
}

# --- 5. Compute Layer (Lambdas) ---
output "lambda_validate_arn" {
  description = "ARN của Lambda Validate"
  value       = aws_lambda_function.validate.arn
}

output "lambda_workflow_starter_arn" {
  description = "ARN của Lambda Workflow Starter"
  value       = aws_lambda_function.workflow_starter.arn
}

output "lambda_start_job_arn" {
  description = "ARN của Lambda Start-Job"
  value       = aws_lambda_function.start_job.arn
}

output "lambda_parse_arn" {
  description = "ARN của Lambda Parse"
  value       = aws_lambda_function.parse.arn
}

output "lambda_notification_arn" {
  description = "ARN của Lambda Notification"
  value       = aws_lambda_function.notification.arn
}

output "workflow_role_arn" {
  description = "Role được Step Functions sử dụng"
  value       = local.workflow_role_arn
}

output "textract_role_arn" {
  description = "Role được Textract sử dụng để publish SNS completion"
  value       = local.textract_role_arn
}

# --- 6. Orchestration (Step Functions) ---
output "step_functions_arn" {
  description = "ARN của Step Functions State Machine điều phối"
  value       = aws_sfn_state_machine.pipeline.arn
}

# --- 7. Cấu hình cho scripts/tv2_preflight.py và tv2_smoke.py ---
# terraform -chdir=infra output -json tv2_config > build/tv2/aws-dev.json
data "aws_caller_identity" "current" {}

output "tv2_config" {
  description = "Định danh không bí mật để TV2 chạy preflight/smoke trên root stack"
  value = {
    region                      = var.aws_region
    expected_account_id         = data.aws_caller_identity.current.account_id
    upload_bucket               = aws_s3_bucket.upload.id
    documents_table             = aws_dynamodb_table.documents.name
    processing_queue_url        = aws_sqs_queue.processing.url
    processing_dlq_url          = aws_sqs_queue.ingestion_dlq.url
    validate_failures_queue_url = aws_sqs_queue.validate_failures.url
    state_machine_arn           = aws_sfn_state_machine.pipeline.arn
    validate_function_name      = aws_lambda_function.validate.function_name
    starter_function_name       = aws_lambda_function.workflow_starter.function_name
  }
}
