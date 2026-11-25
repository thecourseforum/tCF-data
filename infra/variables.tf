variable "region" {
  type    = string
  default = "us-east-1"
}

variable "project" {
  type    = string
  default = "tcf-data"
}

variable "github_repo" {
  type    = string
  default = "thecourseforum/tCF-data"
}

variable "github_branch" {
  type    = string
  default = "course-data"
}

variable "domain_name" {
  type    = string
  default = "data.course.forum"
}

variable "dns_zone_name" {
  type    = string
  default = "course.forum"
}

variable "deployer_role_arn" {
  type    = string
  default = "arn:aws:iam::852302874134:role/tcf-data-deployer"
}

variable "dns_role_arn" {
  type    = string
  default = "arn:aws:iam::011713309463:role/tcf-data-dns"

  validation {
    condition     = can(regex("^arn:aws:iam::011713309463:role/.+", var.dns_role_arn))
    error_message = "dns_role_arn must be an IAM role ARN in Route 53 account 011713309463."
  }
}

variable "create_oidc_provider" {
  type    = bool
  default = true
}
