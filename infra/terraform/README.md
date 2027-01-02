# AWS infrastructure

Everything we use on AWS, as Terraform code. Staging and production share one server.

You need Terraform 1.17, and the AWS CLI with a login: `aws login --profile ai-platform`.

```bash
export AWS_PROFILE=ai-platform
cd infra/terraform
```

## First time
```bash
terraform -chdir=bootstrap init
terraform -chdir=bootstrap apply                     # the bucket for the state
cp terraform.tfvars.example terraform.tfvars         # then fill in
terraform init -backend-config="bucket=$(terraform -chdir=bootstrap output -raw state_bucket)"
```

## Every change
```bash
terraform plan -out=changes.tfplan                   # read it: "destroy" or "replace" can delete data
terraform apply changes.tfplan
```

Never put a secret in these files: Terraform saves every value in its state. Secrets go to SSM Parameter Store.

Always on, this costs about $21 a month, most of it for the server. To save money, stop the server while nobody uses it: `aws ec2 stop-instances --instance-ids "$(terraform output -raw server_id)"`.
Its disk and its address still cost about $6 a month.
