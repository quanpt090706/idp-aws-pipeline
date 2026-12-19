################################################################################
# AWS SDK LAYER
#
# Mọi Lambda ZIP dùng boto3/botocore đã khóa phiên bản thay vì bản có sẵn trong
# runtime (bản đó đổi theo Region và theo thời gian). Document API cần
# botocore >= 1.35 để ký PutObject IfNoneMatch; bản 1.34 báo ParamValidationError.
#
# Tạo file trước khi plan/apply:
#   python scripts/build_lambda_layer.py
################################################################################

locals {
  aws_sdk_layer_zip = "${path.module}/build/aws-sdk-layer.zip"
  aws_sdk_manifest  = try(jsondecode(file("${path.module}/build/aws-sdk-layer.manifest.json")), {})
}

resource "aws_lambda_layer_version" "aws_sdk" {
  layer_name               = "${local.name_prefix}-aws-sdk"
  description              = "boto3/botocore pinned in lambdas/aws-sdk-layer/requirements.txt"
  filename                 = local.aws_sdk_layer_zip
  source_code_hash         = fileexists(local.aws_sdk_layer_zip) ? filebase64sha256(local.aws_sdk_layer_zip) : null
  compatible_runtimes      = ["python3.12"]
  compatible_architectures = ["x86_64"]

  lifecycle {
    precondition {
      condition = try(
        local.aws_sdk_manifest.requirements_sha256 == filesha256("${path.module}/../lambdas/aws-sdk-layer/requirements.txt") &&
        local.aws_sdk_manifest.sha256 == filesha256(local.aws_sdk_layer_zip),
        false
      )
      error_message = "Lambda Layer thiếu hoặc khác phiên bản dependency. Chạy python scripts/build_lambda_layer.py trước khi plan."
    }
  }
}
