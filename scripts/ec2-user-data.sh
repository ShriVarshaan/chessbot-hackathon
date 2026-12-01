#!/bin/bash
# EC2 user data (Ubuntu 24.04 AMI, e.g. c7a.2xlarge): runs once as root at first boot.
# Clones the repo for the `ubuntu` user and runs the setup with the Docker tests.
# Progress: `sudo tail -f /var/log/arena-setup.log` over SSH. Edit REPO if you use a fork.
set -euxo pipefail
REPO="https://github.com/ShriVarshaan/chessbot-hackathon.git"
exec > /var/log/arena-setup.log 2>&1
apt-get update -q
DEBIAN_FRONTEND=noninteractive apt-get install -y -q git docker.io python3-venv python3-pip
systemctl enable --now docker
usermod -aG docker ubuntu
sudo -u ubuntu -H git clone "$REPO" /home/ubuntu/chessbot-hackathon
sudo -u ubuntu -H sg docker -c "bash /home/ubuntu/chessbot-hackathon/scripts/setup_ubuntu.sh --test"
echo ARENA-SETUP-DONE
