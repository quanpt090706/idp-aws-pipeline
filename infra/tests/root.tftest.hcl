# Plan với provider AWS giả lập: không cần credentials, không tạo tài nguyên.
# Cần build layer trước: python scripts/build_lambda_layer.py

mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
}

# Đặt tường minh mọi biến có thể nằm trong infra/terraform.tfvars của người chạy,
# để kết quả test không phụ thuộc cấu hình triển khai cục bộ.
variables {
  enable_dev_dashboard  = false
  team_readers          = []
  tv4_sample_partition  = ""
  tv4_sample_executions = []
  notification_email    = "demo@example.com"
  aws_region            = "us-east-1"
  project_name          = "idp"
  environment           = "dev"
  aws_profile           = "default"
  use_lab_role          = false
  lab_role_arn          = ""
  workflow_role_arn     = ""
  textract_role_arn     = ""
  alert_email           = null
  enable_xray           = false
  log_retention_days    = 7
  vi_ocr_image_digest   = null
  vi_ocr_memory_mb      = 3008
  confidence_threshold  = 80
}

run "personal_account_defaults" {
  command = plan

  assert {
    condition     = aws_sqs_queue.processing.visibility_timeout_seconds >= 6 * aws_lambda_function.workflow_starter.timeout
    error_message = "Visibility timeout phải >= 6 x timeout của Workflow Starter."
  }
  assert {
    condition     = aws_lambda_function.validate.environment[0].variables["QUEUE_DELAY_SECONDS"] == "2"
    error_message = "Validate thiếu QUEUE_DELAY_SECONDS=2."
  }
  assert {
    condition     = aws_lambda_function.validate.memory_size == 256
    error_message = "Validate cần 256 MB để đọc PDF tới 10 MiB khi kiểm tra mật khẩu/hỏng."
  }
  assert {
    condition     = length(aws_lambda_function.vi_ocr) == 0
    error_message = "Chưa có digest thì không tạo Lambda OCR."
  }
  assert {
    condition     = alltrue([for fn in [aws_lambda_function.validate, aws_lambda_function.workflow_starter, aws_lambda_function.start_job, aws_lambda_function.parse, aws_lambda_function.notification, aws_lambda_function.document_api] : length(fn.layers) == 1])
    error_message = "Mọi Lambda ZIP phải gắn layer AWS SDK."
  }
  assert {
    condition     = alltrue([for g in aws_cloudwatch_log_group.lambda : g.retention_in_days == var.log_retention_days])
    error_message = "Log group phải có retention."
  }
  assert {
    condition     = aws_lambda_function.validate.logging_config[0].log_group == "/idp/dev/lambda/validate"
    error_message = "Validate phải ghi log vào log group do Terraform quản lý."
  }
  assert {
    condition     = aws_lambda_function.validate.tracing_config[0].mode == "PassThrough" && aws_sfn_state_machine.pipeline.tracing_configuration[0].enabled == false
    error_message = "X-Ray phải tắt khi enable_xray=false."
  }
  assert {
    condition     = length(aws_sns_topic_subscription.devops_alerts_email) == 0
    error_message = "Không tạo subscription khi alert_email=null."
  }
  assert {
    condition     = toset(keys(output.tv2_config)) == toset(["region", "expected_account_id", "upload_bucket", "documents_table", "processing_queue_url", "processing_dlq_url", "validate_failures_queue_url", "state_machine_arn", "validate_function_name", "starter_function_name"])
    error_message = "tv2_config phải có đúng 10 trường mà scripts/tv2_preflight.py yêu cầu."
  }
  assert {
    condition     = output.tv2_config.expected_account_id == "123456789012"
    error_message = "tv2_config.expected_account_id phải lấy từ caller identity."
  }
  assert {
    condition     = contains(keys(aws_cloudwatch_metric_alarm.lambda_errors), "notification") && aws_cloudwatch_metric_alarm.processing_queue_age.threshold == 300
    error_message = "Thiếu alarm Lambda errors hoặc alarm tuổi message."
  }
  assert {
    condition     = length([for gsi in aws_dynamodb_table.documents.global_secondary_index : gsi if gsi.name == "GSI-user-created" && gsi.hash_key == "PK" && gsi.range_key == "created_at"]) == 1
    error_message = "Documents phải có GSI-user-created(PK, created_at) cho API danh sách."
  }
}

run "academy_lab_role" {
  command = plan

  variables {
    use_lab_role = true
    lab_role_arn = "arn:aws:iam::123456789012:role/LabRole"
  }

  assert {
    condition     = length(aws_iam_role.backend) == 0 && length(aws_iam_role_policy.backend) == 0
    error_message = "Do not provision backend roles in Academy."
  }
  assert {
    condition     = aws_lambda_function.validate.role == "arn:aws:iam::123456789012:role/LabRole" && aws_lambda_function.document_api.role == "arn:aws:iam::123456789012:role/LabRole"
    error_message = "Academy phải dùng LabRole cho Lambda."
  }
  assert {
    condition     = aws_sfn_state_machine.pipeline.role_arn == "arn:aws:iam::123456789012:role/LabRole"
    error_message = "Academy không có workflow_role_arn riêng thì dùng LabRole."
  }
}

run "academy_requires_lab_role_arn" {
  command = plan

  variables {
    use_lab_role = true
  }

  expect_failures = [check.lab_role_configured]
}

run "xray_and_alert_email" {
  command = plan

  variables {
    enable_xray = true
    alert_email = "ops@example.com"
  }

  assert {
    condition     = aws_lambda_function.parse.tracing_config[0].mode == "Active" && aws_sfn_state_machine.pipeline.tracing_configuration[0].enabled
    error_message = "enable_xray=true phải bật tracing."
  }
  assert {
    condition     = length(aws_iam_role_policy_attachment.lambda_xray) == 5 && length(aws_iam_role_policy.workflow_xray) == 1
    error_message = "enable_xray=true phải cấp quyền X-Ray cho role do Terraform tạo."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.document_api_5xx.metric_name == "5xx"
    error_message = "Thiếu alarm 5xx cho Document API."
  }
  assert {
    condition     = aws_sns_topic_subscription.devops_alerts_email[0].endpoint == "ops@example.com"
    error_message = "alert_email phải tạo subscription email."
  }
}

run "reject_invalid_alert_email" {
  command = plan

  variables {
    alert_email = "not-an-email"
  }

  expect_failures = [var.alert_email]
}

run "xray_skips_supplied_workflow_role" {
  command = plan

  variables {
    enable_xray       = true
    workflow_role_arn = "arn:aws:iam::123456789012:role/CustomWorkflow"
  }

  assert {
    condition     = length(aws_iam_role_policy.workflow_xray) == 0 && aws_sfn_state_machine.pipeline.role_arn == "arn:aws:iam::123456789012:role/CustomWorkflow"
    error_message = "Không gắn policy X-Ray vào role workflow do Terraform tạo khi đã dùng role riêng."
  }
}

# Có image OCR: bộ nhớ đổi được để benchmark lần chạy lạnh.
run "vi_ocr_enabled" {
  command = plan

  variables {
    vi_ocr_image_digest = "sha256:0000000000000000000000000000000000000000000000000000000000000000"
    vi_ocr_memory_mb    = 4096
  }

  assert {
    condition     = contains(keys(aws_cloudwatch_metric_alarm.lambda_errors), "vi-ocr")
    error_message = "VietOCR cần alarm khi có image."
  }
  assert {
    condition     = aws_lambda_function.vi_ocr[0].memory_size == 4096 && aws_lambda_function.vi_ocr[0].timeout == 300
    error_message = "vi_ocr_memory_mb phải được áp dụng cho Lambda OCR."
  }
}

run "reject_too_small_ocr_memory" {
  command = plan

  variables {
    vi_ocr_memory_mb = 1024
  }

  expect_failures = [var.vi_ocr_memory_mb]
}

run "team_readers_dev" {
  command = plan
  variables {
    team_readers          = ["tv1", "tv3", "tv4"]
    tv4_sample_partition  = "USER#00000000-0000-0000-0000-000000000000"
    tv4_sample_executions = ["doc-00000000000000000000000000000000"]
  }
  assert {
    condition     = aws_iam_user.reader["tv1"].name == "idp-tv1" && aws_iam_user.reader["tv3"].name == "idp-tv3" && aws_iam_user.reader["tv4"].name == "idp-tv4" && length(aws_iam_user_policy_attachment.reader) == 3
    error_message = "Each dev user needs a dedicated policy."
  }
}

run "deny_readers_outside_dev" {
  command = plan
  variables {
    environment  = "prod"
    team_readers = ["tv3"]
  }
  expect_failures = [aws_iam_user.reader["tv3"]]
}

run "dev_dashboard" {
  command = plan
  variables {
    enable_dev_dashboard = true
  }
  assert {
    condition     = aws_cloudwatch_dashboard.pipeline[0].dashboard_name == "idp-dev-pipeline" && length(local.dashboard_panels) == 8
    error_message = "Dev dashboard needs eight panels."
  }
}

run "least_privilege_with_ocr" {
  command = plan
  variables {
    vi_ocr_image_digest = "sha256:0000000000000000000000000000000000000000000000000000000000000000"
    enable_xray         = true
  }
  assert {
    condition = length(aws_iam_role.backend) == 6 && length(aws_iam_role_policy_attachment.lambda_xray) == 6 && alltrue([
      for key, role in aws_iam_role.backend : role.name == "idp-dev-${key}-role"
    ])
    error_message = "Each backend needs its own execution role and tracing attachment."
  }
  assert {
    condition = alltrue([for key, rules in local.lambda_statements :
      contains(flatten([for rule in rules : rule.Action]), "ses:SendEmail") == (key == "notification") &&
      contains(flatten([for rule in rules : rule.Action]), "iam:PassRole") == (key == "start-job") &&
      contains(flatten([for rule in rules : rule.Action]), "sqs:ReceiveMessage") == (key == "workflow-starter") &&
      contains(flatten([for rule in rules : rule.Action]), "sqs:SendMessage") == (key == "validate") &&
      contains(flatten([for rule in rules : rule.Action]), "states:SendTaskSuccess") == (key == "parse") &&
      contains(flatten([for rule in rules : rule.Action]), "s3:PutObject") == contains(["parse", "vi-ocr"], key)
    ])
    error_message = "Do not share privileged actions between unrelated backend functions."
  }
  assert {
    condition = local.pipeline_arn == "arn:aws:states:us-east-1:123456789012:stateMachine:${aws_sfn_state_machine.pipeline.name}" && (
      local.lambda_statements.notification[1].Condition["ForAllValues:StringEquals"]["ses:Recipients"][0] == var.notification_email
    )
    error_message = "Scope actions to this workflow and the dev mailbox."
  }
}

run "dev_lifecycle" {
  command = plan
  assert {
    condition = toset(keys(aws_s3_bucket_lifecycle_configuration.dev_demo)) == toset(["upload", "results"]) && alltrue([
      for config in aws_s3_bucket_lifecycle_configuration.dev_demo :
      length(config.rule) == 2 &&
      length([for rule in config.rule : rule if try(rule.expiration[0].days == 30 && rule.filter[0].prefix == "demo-expiring/" && rule.status == "Enabled", false)]) == 1 &&
      length([for rule in config.rule : rule if try(rule.abort_incomplete_multipart_upload[0].days_after_initiation == 1 && rule.status == "Enabled", false)]) == 1
    ])
    error_message = "Expire only disposable demo copies. Preserve originals, results and frontend."
  }
}

run "no_demo_lifecycle_on_prod" {
  command = plan
  variables {
    environment = "prod"
  }
  assert {
    condition     = length(aws_s3_bucket_lifecycle_configuration.dev_demo) == 0
    error_message = "Dev retention must not be applied outside dev."
  }
}
