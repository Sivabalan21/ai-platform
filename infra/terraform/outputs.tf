output "server_id" {
  description = "Open a shell: aws ssm start-session --target SERVER_ID"
  value       = aws_instance.server.id
}

output "server_address" {
  value = aws_eip.server.public_ip
}

output "image_repositories" {
  value = { for name, repository in aws_ecr_repository.images : name => repository.repository_url }
}

output "document_buckets" {
  value = { for name, bucket in aws_s3_bucket.documents : name => bucket.bucket }
}

output "deploy_roles" {
  value = { for name, role in aws_iam_role.deploy : name => role.arn }
}
