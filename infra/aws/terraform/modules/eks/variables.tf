variable "name" {
  description = "Name prefix (also the cluster name)."
  type        = string
}

variable "cluster_version" {
  description = "EKS Kubernetes version."
  type        = string
}

variable "private_subnet_ids" {
  description = "Private subnets for worker nodes."
  type        = list(string)
}

variable "public_subnet_ids" {
  description = "Public subnets (for internet-facing load balancers)."
  type        = list(string)
}

variable "node_instance_types" {
  description = "Instance types for the managed node group."
  type        = list(string)
}

variable "node_desired_size" {
  type = number
}

variable "node_min_size" {
  type = number
}

variable "node_max_size" {
  type = number
}

variable "endpoint_public_access" {
  type = bool
}

variable "public_access_cidrs" {
  type = list(string)
}

variable "enable_network_policy" {
  description = "Make the VPC CNI enforce Kubernetes NetworkPolicy (addon setting enableNetworkPolicy). This defaults on because EKS otherwise stores the policies and applies none of them, leaving the unauthenticated model and data services reachable from other workloads. The supported deploy-k8s.sh AWS path requires the ALB subnets (output public_subnet_cidrs) and admits only those sources to frontend, backend and MCP; a plain aws-eks render remains fail-closed. Needs VPC CNI v1.14 or later. This does not enable VPC CNI strict startup mode."
  type        = bool
  default     = true
}

variable "network_policy_required" {
  description = "Reject a cluster plan that disables VPC CNI NetworkPolicy enforcement. The root module enables this guard for production."
  type        = bool
  default     = true
}

variable "require_imdsv2" {
  description = "Require nodes to use a launch template that enforces IMDSv2 and sets the metadata hop limit to 1, so pods off the host network cannot read the node role's credentials. This compatibility input must remain true. Applying this to an existing cluster without the launch template REPLACES the managed node group (every node is recreated). The AWS Load Balancer Controller, and any other controller that reads the instance metadata service, needs its own IRSA role and explicit region and vpcId settings."
  type        = bool
  default     = true

  validation {
    condition     = var.require_imdsv2
    error_message = "require_imdsv2 must be true; node metadata hardening cannot be disabled."
  }
}

variable "tags" {
  type    = map(string)
  default = {}
}
