################################################################################
# ORCHESTRATION LAYER (STEP FUNCTIONS STATE MACHINE)
#
# Quản lý luồng xử lý tài liệu thông minh:
# - Điều phối gọi Lambda Start-Job
# - Tạm dừng chờ callback Textract Async hoàn tất
# - Kích hoạt Lambda Parse bóc tách dữ liệu
################################################################################

locals {
  pipeline = jsondecode(templatefile("${path.module}/step_functions/state_machine.asl.json", {
    DOCUMENTS_TABLE_NAME    = aws_dynamodb_table.documents.name
    START_JOB_LAMBDA_ARN    = aws_lambda_function.start_job.arn
    NOTIFICATION_LAMBDA_ARN = aws_lambda_function.notification.arn
    VI_OCR_LAMBDA_ARN       = try(aws_lambda_function.vi_ocr[0].arn, "")
  }))
  # No unreachable tasks or missing function ARN during the initial ECR bootstrap.
  textract_only = merge(local.pipeline, {
    States = merge({
      for name, state in local.pipeline.States : name => state
      if !contains(["InspectInvoice", "RouteInvoice"], name)
      }, {
      RouteByDocumentType = merge(local.pipeline.States.RouteByDocumentType, {
        Choices = [for rule in local.pipeline.States.RouteByDocumentType.Choices :
          merge(rule, { Next = rule.Next == "InspectInvoice" ? "WaitForTextractInvoiceAnalysis" : rule.Next })
        ]
      })
    })
  })
}

resource "aws_sfn_state_machine" "pipeline" {
  name       = "${local.name_prefix}-pipeline-orchestrator"
  role_arn   = local.workflow_role_arn
  definition = var.vi_ocr_image_digest == null ? jsonencode(local.textract_only) : jsonencode(local.pipeline)

  tracing_configuration {
    enabled = var.enable_xray
  }
}
