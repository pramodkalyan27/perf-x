#!/usr/bin/env bash
set -euo pipefail

# Provision Ubuntu VM with Docker, Docker Compose, Nginx, Let's Encrypt HTTPS, and systemd service.
DOMAIN="${1:?Usage: sudo ./setup_ubuntu.sh <domain.example.org> <admin_email>}"
ADMIN_EMAIL="${2:?Usage: sudo ./setup_ubuntu.sh <domain.example.org> <admin_email>}"
APP_DIR="/opt/ptlc"

apt-get update
apt-get install -y ca-certificates curl gnupg nginx certbot python3-certbot-nginx

# Install Docker Engine + Compose plugin if missing
if ! command -v docker >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo \
    "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu \
    $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | tee /etc/apt/sources.list.d/docker.list >/dev/null
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
fi

mkdir -p "${APP_DIR}/data/artifacts"
cp -r . "${APP_DIR}"
if [ ! -f "${APP_DIR}/.env" ]; then
  cp "${APP_DIR}/.env.example" "${APP_DIR}/.env"
  echo "WARNING: Populate ${APP_DIR}/.env with your secrets before running production workloads."
fi

# Configure Nginx reverse proxy and HTTPS via Certbot
sed "s/__DOMAIN__/${DOMAIN}/g" "${APP_DIR}/infra/nginx.conf" > /etc/nginx/sites-available/ptlc
ln -sf /etc/nginx/sites-available/ptlc /etc/nginx/sites-enabled/ptlc
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl reload nginx

certbot --nginx -d "${DOMAIN}" --non-interactive --agree-tos -m "${ADMIN_EMAIL}" --redirect || \
  echo "Certbot skipped/failed (ensure DNS points to this VM and port 80/443 are open)."

# Install systemd unit and start stack
cp "${APP_DIR}/infra/ptlc.service" /etc/systemd/system/ptlc.service
systemctl daemon-reload
systemctl enable ptlc.service
systemctl restart ptlc.service

echo "PTLC Pipeline deployed at https://${DOMAIN}"
