# --- Docker images ---

resource "aws_ecr_repository" "images" {
  for_each = toset(["api", "worker", "web"])

  name                 = "${local.name}/${each.key}"
  image_tag_mutability = "IMMUTABLE" # a tag always means the same code, which a rollback relies on
  image_scanning_configuration {
    scan_on_push = true
  }
}

# Production runs one of these too, so it must be released before 50 newer versions are built.
resource "aws_ecr_lifecycle_policy" "images" {
  for_each = aws_ecr_repository.images

  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the newest 50, to roll back to"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 50 }
      action       = { type = "expire" }
    }]
  })
}

# --- Uploaded documents ---

resource "aws_s3_bucket" "documents" {
  for_each = local.environments
  bucket   = "${local.name}-documents-${each.key}-${local.account}"
}

resource "aws_s3_bucket_public_access_block" "documents" {
  for_each = aws_s3_bucket.documents

  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "documents" {
  for_each = aws_s3_bucket.documents

  bucket = each.value.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Parts of uploads that never finished cost money but do not show in a list of files.
resource "aws_s3_bucket_lifecycle_configuration" "documents" {
  for_each = aws_s3_bucket.documents

  bucket = each.value.id
  rule {
    id     = "delete-unfinished-uploads"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload {
      days_after_initiation = 2
    }
  }
}

data "aws_iam_policy_document" "only_encrypted" {
  for_each = aws_s3_bucket.documents

  statement {
    sid       = "RefuseUnencryptedConnections"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [each.value.arn, "${each.value.arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "documents" {
  for_each = aws_s3_bucket.documents

  bucket = each.value.id
  policy = data.aws_iam_policy_document.only_encrypted[each.key].json

  depends_on = [aws_s3_bucket_public_access_block.documents]
}
