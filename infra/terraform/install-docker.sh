#!/bin/bash
# Runs once, as root, when the server starts for the first time.
# Its output is in /var/log/cloud-init-output.log.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

# Disk space to use when the memory is full. Slow, but better than a stopped database.
fallocate -l 2G /swapfile
chmod 600 /swapfile
mkswap /swapfile
swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab

# The public address is attached only after the server has started, so wait for the internet.
for _ in {1..60}; do
  if curl -fsS --connect-timeout 5 --max-time 10 -o /dev/null https://download.docker.com; then break; fi
  sleep 5
done

install -d -m 755 /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu noble stable" \
  > /etc/apt/sources.list.d/docker.list

# Without a limit, container logs would fill the disk.
install -d -m 755 /etc/docker
echo '{"log-driver": "json-file", "log-opts": {"max-size": "10m", "max-file": "5"}}' > /etc/docker/daemon.json

# Ubuntu may be installing its own updates at the same time.
apt-get -o DPkg::Lock::Timeout=300 update
apt-get -o DPkg::Lock::Timeout=300 install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
snap install aws-cli --classic # to log in to ECR and to read the secrets

install -d -m 750 /opt/ai-platform # only root can read the .env files that deployments put here
