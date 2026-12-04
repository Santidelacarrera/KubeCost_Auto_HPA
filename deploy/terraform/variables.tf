variable "namespace" {
  type        = string
  default     = "kubecost-auto-hpa-system"
  description = "Target Kubernetes namespace for KubeCost Auto-HPA components."
}

variable "create_namespace" {
  type        = bool
  default     = true
  description = "Whether to create the Kubernetes namespace."
}

variable "release_name" {
  type        = string
  default     = "kubecost-auto-hpa"
  description = "Helm release name."
}

variable "chart_version" {
  type        = string
  default     = "0.1.0"
  description = "Version of the KubeCost Auto-HPA Helm OCI chart."
}

variable "chart_path" {
  type        = string
  default     = ""
  description = "Optional local chart path; empty uses the published OCI chart and chart_version."
}

variable "dry_run" {
  type        = bool
  default     = true
  description = "Keep the operator in observe-only mode; false explicitly enables policy-gated workload changes."
}

variable "operator_replicas" {
  type        = number
  default     = 2
  description = "Number of operator controller replicas for high availability."
  validation {
    condition     = var.operator_replicas >= 1 && floor(var.operator_replicas) == var.operator_replicas
    error_message = "operator_replicas must be a positive integer."
  }
}

variable "engine_replicas" {
  type        = number
  default     = 1
  description = "Engine replicas; more than one requires a shared PostgreSQL Secret in Helm values."
  validation {
    condition     = var.engine_replicas >= 1 && floor(var.engine_replicas) == var.engine_replicas
    error_message = "engine_replicas must be a positive integer."
  }
}

variable "redis_enabled" {
  type        = bool
  default     = true
  description = "Whether to deploy the in-cluster Redis telemetry cache."
}

variable "service_monitor_enabled" {
  type        = bool
  default     = false
  description = "Enable Prometheus Operator ServiceMonitor for automatic metrics scraping."
}

variable "custom_helm_values" {
  type        = map(string)
  default     = {}
  description = "Optional additional Helm values key-value pairs."
}
