variable "dns_profile" {
  type = string
}

variable "project" {
  type    = string
  default = "tcf-data"
}

variable "dns_zone_name" {
  type    = string
  default = "course.forum"
}

variable "app_account_id" {
  type    = string
  default = "852302874134"
}
