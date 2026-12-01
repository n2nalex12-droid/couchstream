#!/usr/bin/env bash
set -euo pipefail

echo "=== CouchStream Bazzite Linux One-Click Setup ==="
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERROR] python3 not found."
  exit 1
fi

# Create isolated venv inside project folder (no rpm-ostree layering required on immutable Bazzite!)
if [ ! -d ".venv" ]; then
  echo "Creating Python virtual environment..."
  python3 -m venv .venv
fi

source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements-linux.txt

# Allow non-root access to /dev/uinput for 2 virtual Xbox 360 gamepads + KB/Mouse
if [ ! -f /etc/udev/rules.d/99-couchstream-uinput.rules ]; then
  echo ""
  echo "Setting up /dev/uinput permission for virtual gamepads (may prompt for sudo password)..."
  echo 'KERNEL=="uinput", MODE="0660", GROUP="input", OPTIONS+="static_node=uinput"' | sudo tee /etc/udev/rules.d/99-couchstream-uinput.rules >/dev/null
  sudo usermod -aG input "$USER" || true
  sudo udevadm control --reload-rules && sudo udevadm trigger || true
fi

# Open firewalld ports for HTTPS signaling (8443/tcp) and LAN discovery (8444/udp)
if command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld; then
  echo "Opening firewalld ports 8443/tcp and 8444/udp..."
  sudo firewall-cmd --add-port=8443/tcp --permanent || true
  sudo firewall-cmd --add-port=8444/udp --permanent || true
  sudo firewall-cmd --reload || true
fi

echo ""
echo "[DONE] Bazzite setup complete! (Log out and back in once if this was your first time joining the 'input' group.)"
echo "To start hosting: ./scripts/start_host_bazzite.sh"
echo "To join as client: ./scripts/start_client_bazzite.sh"
