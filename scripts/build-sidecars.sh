#!/bin/bash
# ============================================================================
# PiTun — build the router-mode sidecar images
# ============================================================================
# dnsmasq (DHCP) and hostapd (WiFi AP) run as containers, but they are NOT
# services in docker-compose.yml: the backend starts and stops them on demand,
# because they only exist while router mode is on. `docker compose up` therefore
# never builds them, and every install path has to do it explicitly.
#
# It lived inline in 03-deploy.sh, which meant boxes installed through
# install.sh — the one-liner, and what pitun-update.sh hands off to — never got
# the images at all: router mode's first enable failed on a missing image.
# One copy, called from both.
#
# Failures warn rather than abort. A box that cannot build these is still a
# perfectly good proxy in gateway mode; only router mode is unavailable, and
# the backend says so clearly when you try to enable it.
#
# Usage: bash build-sidecars.sh [PITUN_DIR] [DOCKER_CMD]
# ============================================================================
set -uo pipefail

PITUN_DIR="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
DOCKER_CMD="${2:-docker}"

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
log()  { echo -e "${GREEN}[+]${NC} $*"; }
warn() { echo -e "${YELLOW}[!]${NC} $*"; }

for sidecar in dnsmasq hostapd; do
    dir="$PITUN_DIR/docker/$sidecar"
    if [ ! -d "$dir" ]; then
        warn "docker/$sidecar not found — skipping (router mode will not be able to start it)"
        continue
    fi
    if $DOCKER_CMD image inspect "pitun-$sidecar:latest" >/dev/null 2>&1; then
        log "pitun-$sidecar image already present"
        continue
    fi
    log "Building pitun-$sidecar sidecar image..."
    # Docker's bridge may lose DNS during gateway setup. Limit host networking
    # to the package download in these two bundled Dockerfiles.
    if ! $DOCKER_CMD build -q -t "pitun-$sidecar:latest" "$dir" >/dev/null 2>&1; then
        # A slow repository can also time out partway through apk add.
        for attempt in 1 2; do
            warn "Retrying pitun-$sidecar with host networking ($attempt/2)..."
            if $DOCKER_CMD build --network=host -q -t "pitun-$sidecar:latest" "$dir" >/dev/null 2>&1; then
                log "Built pitun-$sidecar using host networking"
                continue 2
            fi
        done
        warn "Failed to build pitun-$sidecar. Check Docker and Alpine repository access before enabling router mode."
    fi
done
