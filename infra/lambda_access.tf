# The workflow references the Lambdas. Build its ARN from the same name here
# so that its starter policy can be installed before creating the functions.
locals {
  pipeline_name = "${local.name_prefix}-pipeline-orchestrator"
  pipeline_arn  = "arn:aws:states:${var.aws_region}:${data.aws_caller_identity.current.account_id}:stateMachine:${local.pipeline_name}"
  read_upload = {
    Action   = ["s3:GetObject"]
    Resource = "${aws_s3_bucket.upload.arn}/uploads/*"
  }
  write_result = {
    Action   = ["s3:PutObject"]
    Resource = "${aws_s3_bucket.results.arn}/user_id=*/year=*/month=*/*.json"
  }
  read_update_document = {
    Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
    Resource = aws_dynamodb_table.documents.arn
  }
  lambda_statements = {
    validate = [
      local.read_upload, local.read_update_document,
      {
        Action   = ["sqs:SendMessage"]
        Resource = [aws_sqs_queue.processing.arn, aws_sqs_queue.validate_failures.arn]
      }
    ]
    workflow-starter = [
      {
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
        Resource = aws_sqs_queue.processing.arn
      },
      {
        Action   = ["dynamodb:GetItem"]
        Resource = aws_dynamodb_table.documents.arn
      },
      {
        Action   = ["states:StartExecution"]
        Resource = local.pipeline_arn
      },
      {
        Action   = ["states:DescribeExecution"]
        Resource = "${replace(local.pipeline_arn, ":stateMachine:", ":execution:")}:*"
      }
    ]
    start-job = [
      local.read_upload,
      {
        Action   = ["textract:StartExpenseAnalysis", "textract:StartDocumentAnalysis"]
        Resource = "*"
      },
      {
        Action   = ["dynamodb:PutItem"]
        Resource = aws_dynamodb_table.job_callbacks.arn
      },
      local.pass_textract_role
    ]
    parse = [
      local.write_result,
      {
        Action   = ["textract:GetExpenseAnalysis", "textract:GetDocumentAnalysis"]
        Resource = "*"
      },
      {
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = aws_dynamodb_table.job_callbacks.arn
      },
      {
        Action   = ["dynamodb:UpdateItem"]
        Resource = aws_dynamodb_table.documents.arn
      },
      {
        Action   = ["states:SendTaskSuccess", "states:SendTaskFailure"]
        Resource = "*"
      }
    ]
    notification = [
      local.read_update_document,
      {
        Action   = ["ses:SendEmail"]
        Resource = "arn:aws:ses:${var.aws_region}:${data.aws_caller_identity.current.account_id}:identity/${var.notification_email}"
        Condition = {
          StringEquals                = { "ses:FromAddress" = var.notification_email }
          "ForAllValues:StringEquals" = { "ses:Recipients" = [var.notification_email] }
        }
      }
    ]
    vi-ocr = [local.read_upload, local.write_result, local.read_update_document]
  }
  managed_functions = toset([for key in keys(local.lambda_statements) : key
    if !var.use_lab_role && (key != "vi-ocr" || var.vi_ocr_image_digest != null)
  ])
}

resource "aws_iam_role" "backend" {
  for_each = local.managed_functions
  name     = "${local.name_prefix}-${each.key}-role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "backend" {
  for_each = local.managed_functions
  role     = aws_iam_role.backend[each.key].id
  name     = "${local.name_prefix}-${each.key}-runtime"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${trimsuffix(aws_cloudwatch_log_group.lambda[each.key].arn, ":*")}:*"
      }
    ], [for statement in local.lambda_statements[each.key] : merge(statement, { Effect = "Allow" })])
  })
}
