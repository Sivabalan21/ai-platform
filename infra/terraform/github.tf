# Lets GitHub Actions deploy without a stored AWS key. GitHub signs a token that says which
# repository and environment a job runs for. AWS checks it and returns credentials for an hour.

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

# One role per environment. In GitHub, both environments accept only the main branch, and
# production also waits for an approval. So a job for staging can never touch production.
data "aws_iam_policy_document" "github_can_use_role" {
  for_each = local.environments

  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals" # exact: a pattern could also match other repositories
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["${var.github_subject}:environment:${each.key}"]
    }
  }
}

resource "aws_iam_role" "deploy" {
  for_each = local.environments

  name               = "${local.name}-deploy-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.github_can_use_role[each.key].json
}

# The only command that GitHub can run on the server. A general one would make it root there.
resource "aws_ssm_document" "deploy" {
  for_each = local.environments

  name            = "${local.name}-deploy-${each.key}"
  document_type   = "Command"
  document_format = "JSON"
  content = jsonencode({
    schemaVersion = "2.2"
    description   = "Deploy one version to ${each.key}"
    parameters = {
      version = {
        type           = "String"
        description    = "The git commit, which is also the tag of the images"
        allowedPattern = "^[0-9a-f]{40}$" # it becomes part of a shell command
      }
    }
    mainSteps = [{
      action = "aws:runShellScript"
      name   = "deploy"
      inputs = {
        timeoutSeconds = "900"
        runCommand     = ["/opt/ai-platform/deploy.sh ${each.key} {{ version }}"]
      }
    }]
  })
}

data "aws_iam_policy_document" "deploy" {
  for_each = local.environments

  statement {
    sid       = "RunTheDeployment"
    actions   = ["ssm:SendCommand"]
    resources = [aws_ssm_document.deploy[each.key].arn, aws_instance.server.arn]
  }

  statement {
    sid       = "ReadTheResult"
    actions   = ["ssm:GetCommandInvocation"]
    resources = ["*"] # this action cannot be limited further
  }

  # Images are built once, for staging. Production gets the same ones.
  dynamic "statement" {
    for_each = each.key == "staging" ? [1] : []
    content {
      sid       = "LogInToImageRegistry"
      actions   = ["ecr:GetAuthorizationToken"]
      resources = ["*"] # this action cannot be limited further
    }
  }

  dynamic "statement" {
    for_each = each.key == "staging" ? [1] : []
    content {
      sid = "PushOurImages"
      actions = [
        "ecr:BatchCheckLayerAvailability",
        "ecr:BatchGetImage",
        "ecr:CompleteLayerUpload",
        "ecr:GetDownloadUrlForLayer",
        "ecr:InitiateLayerUpload",
        "ecr:PutImage",
        "ecr:UploadLayerPart",
      ]
      resources = [for repository in aws_ecr_repository.images : repository.arn]
    }
  }
}

resource "aws_iam_role_policy" "deploy" {
  for_each = local.environments

  name   = "deploy"
  role   = aws_iam_role.deploy[each.key].id
  policy = data.aws_iam_policy_document.deploy[each.key].json
}
