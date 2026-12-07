#!/bin/sh
# SPPG CCTV Gateway — one-shot installer (batch provisioning).
#
# Run on a fresh Armbian device (as root):
#   curl -fsSL https://github.com/USER/REPO/raw/main/install.sh | sh
#
# or after cloning:
#   cd sppg-cctv-gateway && sh install.sh
#
# It installs system dependencies, installs the Python packages, copies this
# app to /opt/sppg-cctv-gateway, and enables the systemd service so the panel
# starts automatically on boot.
set -e

APP_DIR="/opt/sppg-cctv-gateway"
REPO="${SPPG_REPO:-}"

echo "==> [1/5] install system packages"
apt-get update -y
apt-get install -y --no-install-recommends \
    python3 python3-pip python3-venv \
    wireguard-tools openvpn iptables iproute2 iputils-ping curl git

echo "==> [2/5] fetch app"
mkdir -p "$APP_DIR"
if [ -d "$APP_DIR/.git" ]; then
    (cd "$APP_DIR" && git pull --ff-only)
elif [ -n "$REPO" ]; then
    git clone "$REPO" "$APP_DIR"
else
    # Run from a local checkout: copy current directory.
    SRC="$(cd "$(dirname "$0")" && pwd)"
    cp -a "$SRC"/. "$APP_DIR"/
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
echo "✅ SPPG CCTV Gateway terpasang."
echo "   Buka:  http://${IP:-<ip-this-device>}:8787"
echo ""
