variable "s3_port" {
  type        = number
  description = "LocalStack port on 127.0.0.1"
  default     = 4566

  validation {
    condition     = var.s3_port == floor(var.s3_port) && var.s3_port >= 1024 && var.s3_port <= 65535
    error_message = "Use an integer loopback port from 1024 through 65535."
  }
}

variable "bucket_name" {
  type        = string
  description = "Disposable local S3 bucket for batch integration tests"
  default     = "nyc-duration-iac"

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$", var.bucket_name))
    error_message = "Use a 3-63 character lowercase S3 bucket name."
  }
}
