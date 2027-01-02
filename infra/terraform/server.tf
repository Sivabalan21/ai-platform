# The newest Ubuntu 24.04 image, published by Canonical.
data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
}

resource "aws_instance" "server" {
  ami                    = data.aws_ssm_parameter.ubuntu.insecure_value
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public.id
  vpc_security_group_ids = [aws_security_group.server.id]
  iam_instance_profile   = aws_iam_instance_profile.server.name
  user_data              = file("${path.module}/install-docker.sh")

  # The databases live on this disk, so deleting the server deletes them.
  disable_api_termination = true

  # Slows down when it is busy for long. The default would go on and charge extra.
  credit_specification {
    cpu_credits = "standard"
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 30 # GB. It can grow later, but never shrink.
    encrypted   = true
  }

  metadata_options {
    http_tokens = "required"
    # The credentials of the role are fetched from the machine. 2 lets containers reach them too.
    http_put_response_hop_limit = 2
  }

  lifecycle {
    # Both change over time, and a new image would replace the server and its data.
    ignore_changes = [ami, user_data]
  }

  tags = { Name = local.name }

  # The setup script needs the internet.
  depends_on = [aws_route_table_association.public]
}

# A fixed address, so that stopping the server to save money does not change its name.
resource "aws_eip" "server" {
  domain   = "vpc"
  instance = aws_instance.server.id
  tags     = { Name = local.name }

  depends_on = [aws_internet_gateway.main]
}
