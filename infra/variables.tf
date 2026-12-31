# Inputs for the local Terraform example. All have safe local defaults.

variable "app_name" {
  description = "Container and network name prefix."
  type        = string
  default     = "deployment-monitoring-platform"
}

variable "image_name" {
  description = "Docker image repository name (local only, never pushed)."
  type        = string
  default     = "deployment-monitoring-platform"
}

variable "image_tag" {
  description = "Image tag to build/run. Pin a release tag here; roll back by applying the previous tag."
  type        = string
  default     = "latest"

  validation {
    condition     = can(regex("^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$", var.image_tag))
    error_message = "image_tag must be a valid Docker tag."
  }
}

variable "environment" {
  description = "Environment label passed to the app as APP_ENV."
  type        = string
  default     = "local"
}

variable "container_port" {
  description = "Port the app listens on inside the container."
  type        = number
  default     = 8000
}

variable "host_port" {
  description = "Port published on localhost."
  type        = number
  default     = 8000

  validation {
    condition     = var.host_port >= 1024 && var.host_port <= 65535
    error_message = "host_port must be between 1024 and 65535."
  }
}
