# What the server may do in AWS. Its credentials are temporary, and nobody has to store them.

data "aws_iam_policy_document" "ec2_can_use_role" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "server" {
  name               = "${local.name}-server"
  assume_role_policy = data.aws_iam_policy_document.ec2_can_use_role.json
}

resource "aws_iam_instance_profile" "server" {
  name = aws_iam_role.server.name
  role = aws_iam_role.server.name
}

data "aws_iam_policy_document" "server" {
  # Lets Systems Manager open a shell and run deployments. AWS has a ready policy for this
  # (AmazonSSMManagedInstanceCore), but it can also read every parameter of the account.
  statement {
    sid = "SystemsManagerAgent"
    actions = [
      "ssm:UpdateInstanceInformation",
      "ssmmessages:CreateControlChannel",
      "ssmmessages:CreateDataChannel",
      "ssmmessages:OpenControlChannel",
      "ssmmessages:OpenDataChannel",
      "ec2messages:AcknowledgeMessage",
      "ec2messages:DeleteMessage",
      "ec2messages:FailMessage",
      "ec2messages:GetEndpoint",
      "ec2messages:GetMessages",
      "ec2messages:SendReply",
    ]
    resources = ["*"] # these actions cannot be limited further
  }

  statement {
    sid       = "LogInToImageRegistry"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"] # this action cannot be limited further
  }

  statement {
    sid = "PullOurImages"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:GetDownloadUrlForLayer",
    ]
    resources = [for repository in aws_ecr_repository.images : repository.arn]
  }

  # Their key belongs to AWS and lets everybody decrypt who may read the parameter.
  statement {
    sid       = "ReadOurSecrets"
    actions   = ["ssm:GetParametersByPath"]
    resources = [for name in local.environments : "arn:aws:ssm:${var.region}:${local.account}:parameter/${local.name}/${name}"]
  }

  statement {
    sid = "ReadAndWriteDocuments"
    actions = [
      "s3:AbortMultipartUpload",
      "s3:DeleteObject",
      "s3:GetObject",
      "s3:PutObject",
    ]
    resources = [for bucket in aws_s3_bucket.documents : "${bucket.arn}/*"]
  }

  # Without this, a missing file looks like a missing permission.
  statement {
    sid       = "ListDocuments"
    actions   = ["s3:ListBucket"]
    resources = [for bucket in aws_s3_bucket.documents : bucket.arn]
  }

  statement {
    sid     = "SendOurEmails"
    actions = ["ses:SendEmail"]
    # While the account is in the SES sandbox, AWS checks this for the recipient too.
    resources = ["arn:aws:ses:${var.region}:${local.account}:identity/*"]
    condition {
      test     = "StringEquals"
      variable = "ses:FromAddress"
      values   = [var.sender_email]
    }
  }
}

resource "aws_iam_role_policy" "server" {
  name   = "server"
  role   = aws_iam_role.server.id
  policy = data.aws_iam_policy_document.server.json
}
