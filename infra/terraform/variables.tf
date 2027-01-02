variable "region" {
  description = "The account can use only the region that AWS assigned to it."
  type        = string
  default     = "us-east-2"
}

variable "instance_type" {
  description = "2 GB of memory is enough for now. Changing this restarts the server and keeps its data."
  type        = string
  default     = "t3.small"
}

variable "alert_email" {
  description = "Gets the alerts about costs."
  type        = string
}

variable "sender_email" {
  description = "The sender of our emails. Amazon sends a link to it that has to be opened once."
  type        = string
}

variable "github_subject" {
  description = "How GitHub names this repository in its tokens. The numbers stay the same when it is renamed, and nobody else can ever get them: gh api repos/OWNER/REPO/actions/oidc/customization/sub"
  type        = string
  default     = "repo:Sivabalan21@80218748/ai-platform@1515582284"
}
