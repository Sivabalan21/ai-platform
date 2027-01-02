# Amazon sends a link to this address. Until it is opened, we cannot send emails from it.
resource "aws_sesv2_email_identity" "sender" {
  email_identity = var.sender_email
}
