variable "name" {
  description = "The environment, also its namespace: staging or prod."
  type        = string
  validation {
    condition     = contains(["staging", "prod"], var.name)
    error_message = "The environments are staging and prod."
  }
}

variable "quota" {
  description = "The namespace's ResourceQuota (hard limits)."
  type        = map(string)
  default = {
    "requests.cpu"    = "3"
    "requests.memory" = "5Gi"
    "limits.cpu"      = "24"
    "limits.memory"   = "10Gi"
    "pods"            = "30"
  }
}

variable "deny_egress" {
  description = "Deny every outgoing connection no policy allows (turn on after the chart's egress policies are synced)."
  type        = bool
  default     = false
}

variable "enforce_pod_security" {
  description = "Refuse any pod that breaks Pod Security \"restricted\" (turn on after its data stores run restricted)."
  type        = bool
  default     = false
}
