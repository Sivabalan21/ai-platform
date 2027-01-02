terraform {
  required_version = "~> 1.17"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
  }

  # The bucket name contains the account number, so it is given at "terraform init". See README.md.
  backend "s3" {
    key          = "platform/terraform.tfstate"
    region       = "us-east-2"
    encrypt      = true
    use_lockfile = true # two people cannot apply at the same time
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = local.name, ManagedBy = "terraform" }
  }
}

data "aws_caller_identity" "current" {}

locals {
  name    = "ai-platform"
  account = data.aws_caller_identity.current.account_id
  # Both run on the same server, as separate Compose projects.
  environments = toset(["staging", "production"])
}
