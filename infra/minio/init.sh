#!/bin/sh
# Creates each bucket with a user that can reach only that bucket. Safe to run again.
set -eu

create_bucket_with_user() {
  bucket=$1 user=$2 password=$3
  mc mb --ignore-existing "store/$bucket"
  mc admin user add store "$user" "$password"
  mc admin policy create store "$bucket-only" "/init/$bucket-policy.json"
  mc admin policy attach store "$bucket-only" --user "$user"
}

create_bucket_with_user documents "$DOCUMENTS_USER" "$DOCUMENTS_PASSWORD"
create_bucket_with_user langfuse "$LANGFUSE_USER" "$LANGFUSE_PASSWORD"
