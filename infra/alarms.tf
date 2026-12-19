################################################################################
# OBSERVABILITY & MONITORING LAYER (CLOUDWATCH ALARMS)
#
# Hệ thống cảnh báo tự động cho pipeline:
# 1. Cảnh báo khi có file/message rơi vào Dead Letter Queue (DLQ)
# 2. Cảnh báo khi Lambda Validate hoặc Parse xảy ra lỗi runtime
# 3. Cảnh báo khi Step Functions State Machine thực thi thất bại
################################################################################

# SNS Topic nhận thông báo cảnh báo khẩn cấp cho đội ngũ DevOps
resource "aws_sns_topic" "devops_alerts" {
  name = "${local.name_prefix}-devops-cloudwatch-alerts"
}

# 1. Cảnh báo Dead Letter Queue: Báo động ngay khi có bất kỳ message lỗi nào rơi vào DLQ
resource "aws_cloudwatch_metric_alarm" "dlq_messages_visible" {
  alarm_name          = "${local.name_prefix}-dlq-has-failed-messages"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Maximum"
  threshold           = 0
  alarm_description   = "Canh bao: Co it nhat 1 message bi loi da roi vao Dead Letter Queue can kiem tra!"
  alarm_actions       = [aws_sns_topic.devops_alerts.arn]

  dimensions = {
    QueueName = aws_sqs_queue.ingestion_dlq.name
  }
}

# Cảnh báo khi Validate lỗi hệ thống và S3 event đã được lưu để phát lại.
resource "aws_cloudwatch_metric_alarm" "validate_failures_visible" {
  alarm_name          = "${local.name_prefix}-validate-failures"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Maximum"
  threshold           = 0
  alarm_description   = "Canh bao: Co S3 event Validate that bai sau retry, can kiem tra va phat lai!"
  alarm_actions       = [aws_sns_topic.devops_alerts.arn]

  dimensions = {
    QueueName = aws_sqs_queue.validate_failures.name
  }
}

# 2. Cảnh báo lỗi runtime của Lambda Validate
resource "aws_cloudwatch_metric_alarm" "lambda_validate_errors" {
  alarm_name          = "${local.name_prefix}-lambda-validate-errors"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "Errors"
  namespace           = "AWS/Lambda"
  period              = 60
  statistic           = "Sum"
  threshold           = 1
  alarm_description   = "Canh bao: Lambda Validate gap loi runtime khi xu ly file upload!"
  alarm_actions       = [aws_sns_topic.devops_alerts.arn]

  dimensions = {
    FunctionName = aws_lambda_function.validate.function_name
  }
}

# 3. Cảnh báo lỗi runtime của Lambda Parse
resource "aws_cloudwatch_metric_alarm" "lambda_parse_errors" {
  alarm_name          = "${local.name_prefix}-lambda-parse-errors"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "Errors"
  namespace           = "AWS/Lambda"
  period              = 60
  statistic           = "Sum"
  threshold           = 1
  alarm_description   = "Canh bao: Lambda Parse gap loi khi boc tach du lieu JSON Textract!"
  alarm_actions       = [aws_sns_topic.devops_alerts.arn]

  dimensions = {
    FunctionName = aws_lambda_function.parse.function_name
  }
}

# 4. Cảnh báo khi Step Functions State Machine thực thi thất bại
resource "aws_cloudwatch_metric_alarm" "step_functions_failed" {
  alarm_name          = "${local.name_prefix}-step-functions-executions-failed"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "ExecutionsFailed"
  namespace           = "AWS/States"
  period              = 60
  statistic           = "Sum"
  threshold           = 1
  alarm_description   = "Canh bao: Luong dieu phoi Step Functions bi fail!"
  alarm_actions       = [aws_sns_topic.devops_alerts.arn]

  dimensions = {
    StateMachineArn = aws_sfn_state_machine.pipeline.arn
  }
}

resource "aws_sns_topic_subscription" "devops_alerts_email" {
  count     = var.alert_email == null ? 0 : 1
  topic_arn = aws_sns_topic.devops_alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# 5. Lỗi runtime của các Lambda chưa có alarm riêng
locals {
  lambda_error_alarms = merge({
    "workflow-starter" = aws_lambda_function.workflow_starter.function_name
    "start-job"        = aws_lambda_function.start_job.function_name
    "document-api"     = aws_lambda_function.document_api.function_name
    "notification"     = aws_lambda_function.notification.function_name
  }, var.vi_ocr_image_digest == null ? {} : { "vi-ocr" = aws_lambda_function.vi_ocr[0].function_name })
}

resource "aws_cloudwatch_log_metric_filter" "notification_delivery" {
  name           = "${local.name_prefix}-notification-delivery"
  log_group_name = aws_cloudwatch_log_group.lambda["notification"].name
  pattern        = "{ $.event = \"notification_delivery_issue\" }"

  metric_transformation {
    name      = "DeliveryIssues"
    namespace = "${local.name_prefix}/Notification"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "notification_delivery" {
  alarm_name          = "${local.name_prefix}-notification-delivery"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = aws_cloudwatch_log_metric_filter.notification_delivery.metric_transformation[0].name
  namespace           = aws_cloudwatch_log_metric_filter.notification_delivery.metric_transformation[0].namespace
  period              = 60
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.devops_alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "lambda_errors" {
  for_each            = local.lambda_error_alarms
  alarm_name          = "${local.name_prefix}-lambda-${each.key}-errors"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "Errors"
  namespace           = "AWS/Lambda"
  period              = 60
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "notBreaching"
  alarm_description   = "Canh bao: Lambda ${each.key} gap loi runtime."
  alarm_actions       = [aws_sns_topic.devops_alerts.arn]

  dimensions = {
    FunctionName = each.value
  }
}

# 6. Workflow Starter trả partial batch failure thì Lambda không tính là Errors,
# nên cần metric EMF StarterRecordFailed do app.py ghi (namespace IDP/Ingestion).
resource "aws_cloudwatch_metric_alarm" "starter_record_failed" {
  alarm_name          = "${local.name_prefix}-starter-record-failed"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 2
  datapoints_to_alarm = 1
  metric_name         = "StarterRecordFailed"
  namespace           = "IDP/Ingestion"
  period              = 60
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "notBreaching"
  alarm_description   = "Canh bao: Workflow Starter tu choi message (sai schema/trang thai), message se vao DLQ sau 5 lan nhan."
  alarm_actions       = [aws_sns_topic.devops_alerts.arn]
}

# 7. Message nằm trong Processing Queue quá 5 phút ở cả 2 kỳ liên tiếp: tắc nghẽn kéo dài.
resource "aws_cloudwatch_metric_alarm" "processing_queue_age" {
  alarm_name          = "${local.name_prefix}-processing-queue-backlog"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 2
  metric_name         = "ApproximateAgeOfOldestMessage"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Maximum"
  threshold           = 300
  treat_missing_data  = "notBreaching"
  alarm_description   = "Canh bao: Processing queue co message cho qua 5 phut."
  alarm_actions       = [aws_sns_topic.devops_alerts.arn]

  dimensions = {
    QueueName = aws_sqs_queue.processing.name
  }
}

# 8. Document API bắt lỗi SDK và trả HTTP 500 hợp lệ, nên Lambda Errors không tăng.
# Theo dõi 5xx ở tầng API Gateway HTTP API.
resource "aws_cloudwatch_metric_alarm" "document_api_5xx" {
  alarm_name          = "${local.name_prefix}-document-api-5xx"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "5xx"
  namespace           = "AWS/ApiGateway"
  period              = 60
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "notBreaching"
  alarm_description   = "Canh bao: Document API tra loi HTTP 5xx."
  alarm_actions       = [aws_sns_topic.devops_alerts.arn]

  dimensions = {
    ApiId = aws_apigatewayv2_api.document_api.id
  }
}
