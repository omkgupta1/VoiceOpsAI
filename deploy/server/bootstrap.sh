#!/usr/bin/env bash
#
# One-time preparation of a fresh Ubuntu 24.04 server. Runs before the code is
# there, so it's piped over SSH from your machine:
#
#     make server-bootstrap      # = ssh … 'sudo bash -s' < deploy/server/bootstrap.sh
#
# Installs Docker from Docker's own apt repository, adds swap, locks SSH to
# keys only and turns on automatic security updates. Safe to re-run.
set -euo pipefail

[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
APP_USER=${SUDO_USER:-voiceops}
export DEBIAN_FRONTEND=noninteractive

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

say "System updates"
apt-get update -q
apt-get upgrade -yq
apt-get install -yq ca-certificates curl gnupg rsync unattended-upgrades

say "Docker Engine + compose plugin"
if ! command -v docker >/dev/null; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  . /etc/os-release
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $VERSION_CODENAME stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -q
  apt-get install -yq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
# live-restore: containers keep running while the Docker daemon itself upgrades.
cat > /etc/docker/daemon.json <<'EOF'
{
  "live-restore": true,
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" }
}
EOF
systemctl enable --now docker
systemctl restart docker
usermod -aG docker "$APP_USER"

say "2 GB swap (headroom for image builds on a 4 GB machine)"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
echo 'vm.swappiness=10' > /etc/sysctl.d/99-voiceops.conf
sysctl -q --system

say "SSH: keys only, no root login"
cat > /etc/ssh/sshd_config.d/99-voiceops.conf <<'EOF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
EOF
sshd -t
systemctl reload ssh

say "Automatic security updates"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF

say "App directory"
install -d -o "$APP_USER" -g "$APP_USER" /opt/voiceops

say "Done. Log out and back in so the docker group applies to $APP_USER."
docker --version
docker compose version
