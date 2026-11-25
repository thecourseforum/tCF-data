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

variable "create_oidc_provider" {
  type    = bool
  default = true
}
