################################################################################
# 1. Biến môi trường và vùng triển khai
################################################################################

variable "aws_region" {
  description = "AWS Region dùng cho dự án (khuyến nghị us-east-1 cho tài khoản cá nhân)"
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Tên định danh dự án, dùng làm tiền tố (prefix) cho toàn bộ tài nguyên"
  type        = string
  default     = "idp"
}

variable "environment" {
  description = "Môi trường triển khai (dev / staging / prod)"
  type        = string
  default     = "dev"
}

################################################################################
# 2. Cấu hình AWS Academy Learner Lab vs tài khoản AWS cá nhân
################################################################################

variable "use_lab_role" {
  description = "Chỉ bật true khi dùng AWS Academy Learner Lab và muốn tái sử dụng LabRole. Tài khoản cá nhân để false để Terraform tự tạo IAM Role."
  type        = bool
  default     = false
}

variable "lab_role_arn" {
  description = "ARN của LabRole trong AWS Academy (chỉ dùng khi use_lab_role = true)."
  type        = string
  default     = ""
}

variable "workflow_role_arn" {
  description = "ARN role có trust states.amazonaws.com. Để trống sẽ dùng LabRole ở Academy hoặc role do Terraform tạo ngoài Academy."
  type        = string
  default     = ""
}

variable "textract_role_arn" {
  description = "ARN role có trust textract.amazonaws.com và quyền publish SNS. Để trống sẽ dùng LabRole ở Academy hoặc role do Terraform tạo ngoài Academy."
  type        = string
  default     = ""
}

variable "confidence_threshold" {
  description = "Ngưỡng confidence để TV3 gắn NEEDS_REVIEW."
  type        = number
  default     = 80

  validation {
    condition     = var.confidence_threshold >= 0 && var.confidence_threshold <= 100
    error_message = "confidence_threshold phải nằm trong khoảng 0 đến 100."
  }
}

################################################################################
# 3. Cấu hình vận hành và giám sát (DevOps)
################################################################################

variable "log_retention_days" {
  description = "Số ngày lưu log CloudWatch (đặt 7 ngày để tối ưu chi phí)"
  type        = number
  default     = 7
}

variable "notification_email" {
  description = "Email đã xác thực trong SES, dùng làm sender và recipient chung cho thông báo kết quả."
  type        = string

  validation {
    condition     = length(trimspace(var.notification_email)) > 0 && can(regex("^[^@[:space:]]+@[^@[:space:]]+\\.[^@[:space:]]+$", var.notification_email))
    error_message = "notification_email phải là địa chỉ email đã verify trong SES."
  }
}

variable "aws_profile" {
  description = "AWS CLI profile dùng để deploy (tài khoản cá nhân: idp-dev)"
  type        = string
  default     = "default"
}
variable "alert_email" {
  description = "Email nhận cảnh báo CloudWatch qua SNS (phải bấm xác nhận trong email). Để null nếu chưa cần."
  type        = string
  default     = null

  validation {
    condition     = var.alert_email == null || can(regex("^[^@[:space:]]+@[^@[:space:]]+\\.[^@[:space:]]+$", var.alert_email))
    error_message = "alert_email phải là địa chỉ email hợp lệ hoặc null."
  }
}

variable "enable_xray" {
  description = "Bật X-Ray Active tracing cho Lambda và Step Functions. Mặc định tắt vì role AWS Academy có thể thiếu quyền xray:*."
  type        = bool
  default     = false
}
