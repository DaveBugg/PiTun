#!/bin/bash
# ============================================================================
# PiTun VM Setup Script — Full integration environment
# ============================================================================
# Run on a clean Debian 12 / Ubuntu 22.04+ VM (VirtualBox, Proxmox, etc.)
#
# Prerequisites:
#   - VM with 2GB+ RAM, 10GB+ disk
#   - Network: bridged adapter (gets LAN IP from router)
#   - SSH access or console
#
# Usage:
#   curl -sSL https://raw.githubusercontent.com/.../setup-vm.sh | bash
#   # or copy this file and run:
#   chmod +x setup-vm.sh && sudo ./setup-vm.sh
#
# After setup:
#   - PiTun UI: https://<VM_IP>  (HTTP on :80 also works)
#   - API: https://<VM_IP>/api/docs
#   - Default login: admin / password
#
# To test TPROXY: set a device's gateway to <VM_IP>
# ============================================================================

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log()  { echo -e "${GREEN}[+]${NC} $*"; }
warn() { echo -e "${YELLOW}[!]${NC} $*"; }
err()  { echo -e "${RED}[x]${NC} $*"; exit 1; }

# ── Check root ──
[[ $EUID -ne 0 ]] && err "Run as root: sudo $0"

# ── System info ──
log "System: $(uname -srm)"
log "Distro: $(cat /etc/os-release | grep PRETTY_NAME | cut -d= -f2)"

# ── 1. Install system dependencies ──
log "Installing system packages..."
apt-get update -qq
apt-get install -y -qq \
    curl git docker.io docker-compose-plugin \
    nftables iproute2 net-tools sqlite3 \
    python3 python3-pip \
    > /dev/null 2>&1

# Enable and start Docker
systemctl enable docker
systemctl start docker

# Enable IP forwarding
log "Enabling IP forwarding..."
sysctl -w net.ipv4.ip_forward=1
echo "net.ipv4.ip_forward = 1" > /etc/sysctl.d/99-pitun.conf

# Disable avahi-daemon (uses port 5353 which xray DNS needs)
if systemctl is-active --quiet avahi-daemon 2>/dev/null; then
    log "Disabling avahi-daemon (frees port 5353 for xray DNS)..."
    systemctl stop avahi-daemon 2>/dev/null || true
    systemctl stop avahi-daemon.socket 2>/dev/null || true
    systemctl disable avahi-daemon 2>/dev/null || true
    systemctl disable avahi-daemon.socket 2>/dev/null || true
    systemctl mask avahi-daemon 2>/dev/null || true
fi

# Free DNS ports (53 / 5353) and remove systemd-resolved.
# Debian 12 / Ubuntu 22.04+ ship systemd-resolved ACTIVE by default — it
# holds the 127.0.0.53:53 stub AND owns /etc/resolv.conf (a symlink it keeps
# rewriting), clobbering the resolvers PiTun sets. That's the root of the
# "hostname stops resolving on the box" symptom, and it bites VM installs
# harder than the RPi. Remove it and make /etc/resolv.conf a plain,
# PiTun-owned file. Mirror of 02-install-stack.sh §1c / 03-deploy.sh §1b-2.
log "Checking DNS ports 53 / 5353..."
if command -v ss >/dev/null 2>&1; then
    listeners=$(ss -lntuH 2>/dev/null | grep -E ':(53|5353)[[:space:]]' || true)
    [ -n "$listeners" ] && { warn "listeners on DNS ports before cleanup:"; echo "$listeners"; }
fi
if systemctl is-active --quiet systemd-resolved 2>/dev/null \
   || systemctl is-enabled --quiet systemd-resolved 2>/dev/null; then
    warn "systemd-resolved holds 127.0.0.53:53 and manages resolv.conf — removing it..."
    systemctl stop systemd-resolved 2>/dev/null || true
    systemctl disable systemd-resolved 2>/dev/null || true
    systemctl mask systemd-resolved 2>/dev/null || true
    if [ -L /etc/resolv.conf ] || ! grep -q '^nameserver' /etc/resolv.conf 2>/dev/null; then
        rm -f /etc/resolv.conf
        printf 'nameserver 1.1.1.1\nnameserver 8.8.8.8\n' > /etc/resolv.conf
    fi
    log "systemd-resolved removed; /etc/resolv.conf is now static"
fi
# Sanity: can the box resolve names now? (its own hostname + a public name)
if getent hosts "$(hostname)" >/dev/null 2>&1 \
   && timeout 5 getent hosts github.com >/dev/null 2>&1; then
    log "DNS/hostname resolution OK"
else
    warn "Name resolution still failing — check /etc/resolv.conf and connectivity"
fi

# Disable desktop GUI if running (saves ~200MB RAM)
if systemctl get-default | grep -q graphical; then
    log "Disabling desktop GUI (not needed for proxy server)..."
    systemctl set-default multi-user.target
fi

# Enable TPROXY kernel module
modprobe nft_tproxy 2>/dev/null || true
modprobe xt_TPROXY 2>/dev/null || true

# ── 2. Install xray-core ──
log "Installing xray-core..."
XRAY_VERSION="26.11.9"
ARCH=$(uname -m)
case "$ARCH" in
    x86_64)  XRAY_ARCH="64" ;;
    aarch64) XRAY_ARCH="arm64-v8a" ;;
    armv7l)  XRAY_ARCH="arm32-v7a" ;;
    *)       err "Unsupported arch: $ARCH" ;;
esac

XRAY_URL="https://github.com/XTLS/Xray-core/releases/download/v${XRAY_VERSION}/Xray-linux-${XRAY_ARCH}.zip"
mkdir -p /tmp/xray-install
cd /tmp/xray-install
curl -sSL -o xray.zip "$XRAY_URL"
apt-get install -y -qq unzip > /dev/null 2>&1
unzip -o xray.zip > /dev/null 2>&1
install -m 755 xray /usr/local/bin/xray
mkdir -p /usr/local/share/xray
cp -f geoip.dat geosite.dat /usr/local/share/xray/ 2>/dev/null || true
cd /
rm -rf /tmp/xray-install

log "xray version: $(/usr/local/bin/xray version | head -1)"

# ── 3. Clone PiTun ──
PITUN_DIR="/opt/pitun"
if [ -d "$PITUN_DIR" ]; then
    warn "PiTun already exists at $PITUN_DIR — pulling latest..."
    cd "$PITUN_DIR"
    git pull || true
else
    log "Cloning PiTun..."
    REPO_URL="${PITUN_REPO_URL:-}"
    if [ -z "$REPO_URL" ]; then
        err "Set PITUN_REPO_URL env var or copy pitun to $PITUN_DIR manually."
        err "Example: PITUN_REPO_URL=https://github.com/user/pitun.git bash setup-vm.sh"
        exit 1
    fi
    git clone "$REPO_URL" "$PITUN_DIR" || {
        err "Git clone failed. Check the URL and try again."
        exit 1
    }
fi
cd "$PITUN_DIR"

# ── 4. Create .env ──
VM_IP=$(hostname -I | awk '{print $1}')
log "VM IP: $VM_IP"

if [ ! -f .env ]; then
    log "Creating .env..."
    SECRET_KEY=$(openssl rand -hex 32)
    # LAN port is detected, not assumed: a wrong INTERFACE means the TPROXY
    # rules attach to a port that doesn't exist and the proxy silently sees
    # no traffic at all.
    DETECTED_IF=$(ip -o -4 route show to default 2>/dev/null | awk '{print $5}' | head -n1)

    cat > .env << EOF
# PiTun configuration — generated by setup-vm.sh
SECRET_KEY=${SECRET_KEY}
BACKEND_PORT=8000
DATABASE_URL=sqlite:///./data/pitun.db

# xray
XRAY_BINARY=/usr/local/bin/xray
XRAY_CONFIG_PATH=/tmp/pitun/config.json
XRAY_GEOIP_PATH=/usr/local/share/xray/geoip.dat
XRAY_GEOSITE_PATH=/usr/local/share/xray/geosite.dat
XRAY_LOG_LEVEL=info

# Network
TPROXY_PORT_TCP=7893
TPROXY_PORT_UDP=7894
DNS_PORT=5353
INTERFACE=${DETECTED_IF:-eth0}
LAN_CIDR=192.168.1.0/24
GATEWAY_IP=${VM_IP}

# GeoData
GEOIP_URL=https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geoip.dat
GEOSITE_URL=https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geosite.dat

# Frontend (relative paths — works with any IP via Caddy/nginx reverse proxy)
VITE_API_BASE_URL=/api
VITE_WS_BASE_URL=

# CORS
CORS_ORIGINS=http://localhost:5173,http://localhost:3000,http://${VM_IP},http://${VM_IP}:3000
EOF
    log ".env created with SECRET_KEY and VM_IP=${VM_IP}"
else
    warn ".env already exists — keeping it"
fi

# ── 5. Build and start ──
log "Building Docker containers..."
mkdir -p data
# The stack cannot come up without a TLS certificate: nginx aborts on
# `listen 443 ssl` when the files are missing, and it is the only service
# publishing 80 and 443 — so the panel is unreachable on both ports, which
# reads as "the install did nothing".
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/gen-cert.sh" "$VM_IP"     || warn "cert generation failed — the panel may not start"

# Router-mode sidecars aren't compose services, so `compose up` never builds
# them and router mode would fail on first enable.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/build-sidecars.sh" "$PITUN_DIR" "docker" || true

docker compose up -d --build 2>&1 | tail -5
python3 -I "$PITUN_DIR/scripts/refresh_host_doh.py" || warn "Check pitun-host-doh.service after failed worker update"

# Wait for backend to be ready
log "Waiting for backend..."
for i in $(seq 1 30); do
    # Port 80/443, not 3000: nothing has ever published 3000, so this loop
    # could only ever time out and then declare success anyway.
    if curl -sk https://localhost/health > /dev/null 2>&1 \
       || curl -s http://localhost/health > /dev/null 2>&1; then
        break
    fi
    sleep 1
done

# ── 6. Verify ──
echo ""
log "============================================"
log "  PiTun is ready!"
log "============================================"
echo ""
HEALTH=$(curl -sk https://localhost/health 2>/dev/null || curl -s http://localhost/health)
echo "Health check: $HEALTH"
echo ""
echo "  UI:       https://${VM_IP}  (or http://${VM_IP})"
echo "  API docs: https://${VM_IP}/api/docs"
echo "  Login:    admin / password"
echo ""
echo "  To proxy a device, set its gateway to: ${VM_IP}"
echo ""
echo "  Password reset:"
echo "    docker exec pitun-backend bash /app/scripts/reset-password.sh newpassword"
echo ""
echo "  Run tests:"
echo "    docker exec pitun-backend pip install pytest -q"
echo "    docker exec pitun-backend python -m pytest tests/ -v"
echo ""
