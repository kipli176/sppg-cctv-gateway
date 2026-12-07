#!/bin/sh
# SPPG CCTV Gateway — one-shot installer (batch provisioning).
#
# Run on a fresh Armbian device (as root), either via curl from GitHub:
#   curl -fsSL https://raw.githubusercontent.com/kipli176/sppg-cctv-gateway/master/install.sh | sh
#
# or after cloning:
#   cd /opt && git clone https://github.com/kipli176/sppg-cctv-gateway.git
#   cd sppg-cctv-gateway && sh install.sh
#
# It installs system dependencies, installs the Python packages, puts this
# app in /opt/sppg-cctv-gateway, and enables the systemd service so the panel
# starts automatically on boot.
set -e

APP_DIR="/opt/sppg-cctv-gateway"
REPO="${SPPG_REPO:-https://github.com/kipli176/sppg-cctv-gateway.git}"

echo "==> [1/5] install system packages"
apt-get update -y
apt-get install -y --no-install-recommends \
    python3 python3-pip \
    wireguard-tools openvpn iptables iproute2 iputils-ping curl git

echo "==> [2/5] fetch app"
if [ -d "$APP_DIR/.git" ]; then
    (cd "$APP_DIR" && git pull --ff-only)
else
    git clone "$REPO" "$APP_DIR"
fi

echo "==> [3/5] install python deps"
cd "$APP_DIR"
python3 -m pip install --break-system-packages -r requirements.txt

echo "==> [4/5] install systemd service"
install -m 0644 sppg-gateway.service /etc/systemd/system/sppg-gateway.service
systemctl daemon-reload
systemctl enable sppg-gateway.service

echo "==> [5/5] start service"
systemctl restart sppg-gateway.service

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo ""
echo "OK SPPG CCTV Gateway terpasang."
echo "   Buka:  http://${IP:-<ip-this-device>}:8787"
echo ""
