################################################################################
# CLOUDWATCH LOG GROUPS CHO LAMBDA
#
# Terraform tạo log group có retention (var.log_retention_days) rồi trỏ từng
# Lambda vào đó bằng logging_config. Dùng tên riêng /<project>/<env>/lambda/...
# để không đụng log group /aws/lambda/... mà Lambda có thể đã tự tạo ở lần
# deploy trước (Terraform sẽ báo ResourceAlreadyExists nếu trùng tên).
################################################################################

locals {
  lambda_log_groups = toset([
    "validate", "workflow-starter", "start-job", "parse", "notification", "document-api", "vi-ocr",
  ])
}

resource "aws_cloudwatch_log_group" "lambda" {
  for_each          = local.lambda_log_groups
  name              = "/${var.project_name}/${var.environment}/lambda/${each.key}"
  retention_in_days = var.log_retention_days
}
