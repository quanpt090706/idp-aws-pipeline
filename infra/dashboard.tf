# Optional on Academy accounts where dashboards may not be permitted.
variable "enable_dev_dashboard" {
  type    = bool
  default = false
}

locals {
  dashboard_functions = ["document-api", "validate", "workflow-starter", "vi-ocr"]
  dashboard_panels = [
    {
      title   = "Lambda concurrent executions"
      stat    = "Maximum"
      metrics = [for f in local.dashboard_functions : ["AWS/Lambda", "ConcurrentExecutions", "FunctionName", "${local.name_prefix}-${f}"]]
    },
    {
      title   = "Lambda throttles"
      stat    = "Sum"
      metrics = [for f in local.dashboard_functions : ["AWS/Lambda", "Throttles", "FunctionName", "${local.name_prefix}-${f}"]]
    },
    {
      title   = "SQS waiting and in flight"
      stat    = "Maximum"
      metrics = [for m in ["ApproximateNumberOfMessagesVisible", "ApproximateNumberOfMessagesNotVisible"] : ["AWS/SQS", m, "QueueName", aws_sqs_queue.processing.name]]
    },
    {
      title   = "Oldest waiting message (seconds)"
      stat    = "Maximum"
      metrics = [["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", aws_sqs_queue.processing.name]]
    },
    {
      title   = "Workflow outcomes"
      stat    = "Sum"
      metrics = [for m in ["ExecutionsStarted", "ExecutionsSucceeded", "ExecutionsFailed", "ExecutionsTimedOut"] : ["AWS/States", m, "StateMachineArn", aws_sfn_state_machine.pipeline.arn]]
    },
    {
      title   = "OCR and workflow p95 (ms)"
      stat    = "p95"
      metrics = [["AWS/Lambda", "Duration", "FunctionName", "${local.name_prefix}-vi-ocr"], ["AWS/States", "ExecutionTime", "StateMachineArn", aws_sfn_state_machine.pipeline.arn]]
    },
    {
      title   = "Lambda errors"
      stat    = "Sum"
      metrics = [for f in local.lambda_log_groups : ["AWS/Lambda", "Errors", "FunctionName", "${local.name_prefix}-${f}"]]
    },
    {
      title   = "Dead letters and validation failures"
      stat    = "Maximum"
      metrics = [for q in [aws_sqs_queue.ingestion_dlq.name, aws_sqs_queue.validate_failures.name] : ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", q]]
    }
  ]
}

resource "aws_cloudwatch_dashboard" "pipeline" {
  count          = var.enable_dev_dashboard && var.environment == "dev" ? 1 : 0
  dashboard_name = "${local.name_prefix}-pipeline"
  dashboard_body = jsonencode({
    start = "-PT3H"
    widgets = [for i, panel in local.dashboard_panels : {
      type       = "metric"
      x          = i % 2 * 12
      y          = floor(i / 2) * 6
      width      = 12
      height     = 6
      properties = merge(panel, { region = var.aws_region, period = 60, view = "timeSeries" })
    }]
  })
}
