# Opt in on the shared dev stack only. Console login profiles are provisioned
# separately so credentials never enter a Terraform plan or state.
variable "team_readers" {
  type    = set(string)
  default = []
  validation {
    condition     = length(setsubtract(var.team_readers, ["tv1", "tv3", "tv4"])) == 0
    error_message = "Supported dev readers are tv1, tv3 and tv4."
  }
}

variable "tv4_sample_partition" {
  type    = string
  default = ""
  validation {
    condition     = var.tv4_sample_partition == "" || can(regex("^USER#[a-fA-F0-9-]{36}$", var.tv4_sample_partition))
    error_message = "Use a dedicated synthetic Cognito partition key."
  }
}

variable "tv4_sample_executions" {
  type    = set(string)
  default = []
  validation {
    condition     = alltrue([for name in var.tv4_sample_executions : can(regex("^doc-[a-f0-9]{32}$", name))])
    error_message = "Specify exact execution names for completed synthetic tests."
  }
}

locals {
  reader_services = {
    tv3 = ["vi-ocr", "start-job", "parse"]
    tv4 = ["notification"]
  }
  reader_mfa     = { Bool = { "aws:MultiFactorAuthPresent" = "true" } }
  reader_account = data.aws_caller_identity.current.account_id
  review_prefix  = "team-samples/"
  sample_execution_arns = [for name in var.tv4_sample_executions :
    "${replace(aws_sfn_state_machine.pipeline.arn, ":stateMachine:", ":execution:")}:${name}"
  ]
  tv1_config_reads = [
    {
      Action = ["s3:GetBucketLocation", "s3:GetBucketPublicAccessBlock", "s3:GetBucketPolicy",
        "s3:GetBucketPolicyStatus", "s3:GetBucketCORS", "s3:GetEncryptionConfiguration",
        "s3:GetBucketVersioning", "s3:GetBucketTagging", "s3:GetBucketOwnershipControls",
      "s3:GetBucketAcl", "s3:GetBucketNotification"]
      Resource = [aws_s3_bucket.frontend.arn, aws_s3_bucket.upload.arn, aws_s3_bucket.results.arn]
    },
    {
      Action   = ["cloudfront:GetDistribution", "cloudfront:GetDistributionConfig", "cloudfront:ListTagsForResource"]
      Resource = [aws_cloudfront_distribution.frontend.arn]
    },
    {
      Action   = ["cloudfront:GetOriginAccessControl", "cloudfront:GetOriginAccessControlConfig"]
      Resource = ["arn:aws:cloudfront::${local.reader_account}:origin-access-control/${aws_cloudfront_origin_access_control.frontend.id}"]
    },
    {
      Action = ["cognito-idp:DescribeUserPool", "cognito-idp:DescribeUserPoolClient",
      "cognito-idp:ListUserPoolClients", "cognito-idp:ListTagsForResource"]
      Resource = [aws_cognito_user_pool.frontend.arn]
    },
    {
      Action = ["apigateway:GET"]
      Resource = [
        "arn:aws:apigateway:${var.aws_region}::/apis/${aws_apigatewayv2_api.document_api.id}",
        "arn:aws:apigateway:${var.aws_region}::/apis/${aws_apigatewayv2_api.document_api.id}/*"
      ]
    }
  ]
  workflow_reads = concat([
    {
      Action   = ["states:DescribeStateMachine", "states:ListExecutions"]
      Resource = aws_sfn_state_machine.pipeline.arn
    }
    ], length(local.sample_execution_arns) == 0 ? [] : [{
      Action   = ["states:DescribeExecution", "states:GetExecutionHistory"]
      Resource = local.sample_execution_arns
  }])
}

resource "aws_iam_user" "reader" {
  for_each = var.team_readers
  name     = "${var.project_name}-${each.key}"
  lifecycle {
    precondition {
      condition     = var.environment == "dev" && !var.use_lab_role
      error_message = "Team accounts belong to the personal dev stack only."
    }
  }
}

resource "aws_iam_policy" "reader" {
  for_each = aws_iam_user.reader
  name     = "${local.name_prefix}-${each.key}-read"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Effect   = "Allow"
        Action   = ["iam:GetAccountPasswordPolicy", "iam:ListVirtualMFADevices"]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = ["iam:GetUser", "iam:ChangePassword", "iam:ListMFADevices", "iam:EnableMFADevice", "iam:ResyncMFADevice"]
        Resource = "arn:aws:iam::${local.reader_account}:user/${each.value.name}"
      },
      {
        Effect   = "Allow"
        Action   = "iam:CreateVirtualMFADevice"
        Resource = "arn:aws:iam::${local.reader_account}:mfa/${each.value.name}"
      },
      {
        Effect    = "Allow"
        Action    = ["signin:AuthorizeOAuth2Access", "signin:CreateOAuth2Token"]
        Resource  = "arn:aws:signin:*:${local.reader_account}:oauth2/public-client/localhost"
        Condition = local.reader_mfa
      },
      ], [for rule in local.tv1_config_reads : merge(rule, {
        Effect = "Allow", Condition = local.reader_mfa
        }) if each.key == "tv1"], [for rule in [
        {
          Effect    = "Allow"
          Action    = "logs:DescribeLogGroups"
          Resource  = "*"
          Condition = merge(local.reader_mfa, { StringEquals = { "aws:RequestedRegion" = var.aws_region } })
        },
        {
          Effect = "Allow"
          Action = ["logs:DescribeLogStreams", "logs:GetLogEvents", "logs:FilterLogEvents"]
          Resource = flatten([for fn in lookup(local.reader_services, each.key, []) : [
            "${aws_cloudwatch_log_group.lambda[fn].arn}:*",
            "arn:aws:logs:${var.aws_region}:${local.reader_account}:log-group:/aws/lambda/${local.name_prefix}-${fn}:*"
          ]])
          Condition = local.reader_mfa
        },
        {
          Effect    = "Allow"
          Action    = "s3:GetBucketLocation"
          Resource  = aws_s3_bucket.results.arn
          Condition = local.reader_mfa
        },
        {
          Effect    = "Allow"
          Action    = "s3:ListBucket"
          Resource  = aws_s3_bucket.results.arn
          Condition = merge(local.reader_mfa, { StringLike = { "s3:prefix" = "${local.review_prefix}*" } })
        },
        {
          Effect    = "Allow"
          Action    = "s3:GetObject"
          Resource  = "${aws_s3_bucket.results.arn}/${local.review_prefix}*.json"
          Condition = local.reader_mfa
        }
        ] : rule if each.key != "tv1"], [for rule in local.workflow_reads : merge(rule, {
          Effect = "Allow", Condition = local.reader_mfa
        }) if each.key == "tv4"], each.key == "tv4" && var.tv4_sample_partition != "" ? [{
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:Query"]
        Resource = aws_dynamodb_table.documents.arn
        Condition = merge(local.reader_mfa, {
          "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = [var.tv4_sample_partition] }
          Null                        = { "dynamodb:LeadingKeys" = "false" }
        })
    }] : [])
  })
}

resource "aws_iam_user_policy_attachment" "reader" {
  for_each   = aws_iam_user.reader
  user       = each.value.name
  policy_arn = aws_iam_policy.reader[each.key].arn
}
