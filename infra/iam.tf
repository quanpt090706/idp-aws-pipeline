################################################################################
# RUNTIME IAM FOR THE ROOT DEV STACK
#
# AWS Academy thường yêu cầu dùng role có sẵn. Ngoài Academy, Terraform tạo
# role riêng cho Lambda, Step Functions và Textract với trust policy đúng.
################################################################################

resource "aws_iam_role" "workflow" {
  count = var.use_lab_role ? 0 : 1
  name  = "${local.name_prefix}-workflow-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "states.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role" "textract_publish" {
  count = var.use_lab_role ? 0 : 1
  name  = "${local.name_prefix}-textract-sns-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "textract.amazonaws.com" }
    }]
  })
}

locals {
  pass_textract_role = {
    Effect   = "Allow"
    Action   = "iam:PassRole"
    Resource = local.textract_role_arn
    Condition = {
      StringEquals = { "iam:PassedToService" = "textract.amazonaws.com" }
    }
  }
  workflow_role_arn = var.workflow_role_arn != "" ? var.workflow_role_arn : (
    var.use_lab_role ? var.lab_role_arn : aws_iam_role.workflow[0].arn
  )
  textract_role_arn = var.textract_role_arn != "" ? var.textract_role_arn : (
    var.use_lab_role ? var.lab_role_arn : aws_iam_role.textract_publish[0].arn
  )
}

resource "aws_iam_role_policy" "textract_publish" {
  count = var.use_lab_role ? 0 : 1
  name  = "${local.name_prefix}-textract-publish-sns"
  role  = aws_iam_role.textract_publish[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "sns:Publish"
      Resource = aws_sns_topic.textract_complete.arn
    }]
  })
}

resource "aws_iam_role_policy" "workflow" {
  count = var.use_lab_role ? 0 : 1
  name  = "${local.name_prefix}-workflow"
  role  = aws_iam_role.workflow[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = aws_dynamodb_table.documents.arn
      },
      {
        Effect = "Allow"
        Action = "lambda:InvokeFunction"
        Resource = concat([
          aws_lambda_function.start_job.arn,
          aws_lambda_function.notification.arn
        ], aws_lambda_function.vi_ocr[*].arn)
      }
    ]
  })
}

# X-Ray (tùy chọn): chỉ thêm quyền khi Terraform tự quản role. Với LabRole,
# TV5 phải xác nhận role có xray:PutTraceSegments trước khi bật enable_xray.
resource "aws_iam_role_policy_attachment" "lambda_xray" {
  for_each   = var.enable_xray ? local.managed_functions : toset([])
  role       = aws_iam_role.backend[each.key].name
  policy_arn = "arn:aws:iam::aws:policy/AWSXRayDaemonWriteAccess"
}

resource "aws_iam_role_policy_attachment" "document_api_xray" {
  count      = var.enable_xray && !var.use_lab_role ? 1 : 0
  role       = aws_iam_role.document_api[0].name
  policy_arn = "arn:aws:iam::aws:policy/AWSXRayDaemonWriteAccess"
}

resource "aws_iam_role_policy" "workflow_xray" {
  # Role do người dùng cung cấp (workflow_role_arn) phải tự có quyền xray:Put*.
  count = var.enable_xray && !var.use_lab_role && var.workflow_role_arn == "" ? 1 : 0
  name  = "${local.name_prefix}-workflow-xray"
  role  = aws_iam_role.workflow[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"]
      Resource = "*"
    }]
  })
}
