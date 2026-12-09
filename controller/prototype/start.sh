#!/bin/sh
set -eu
role=$1
ip link show wg-fleet >/dev/null 2>&1 || ip link add wg-fleet type wireguard
if [ "$role" = box ]; then
    ip address replace 198.51.100.2/32 dev wg-fleet
    wg set wg-fleet private-key /keys/wg.key peer "$(cat /keys/peer.pub)" allowed-ips 198.51.100.1/32 endpoint relay:51820 persistent-keepalive 5
    peer=198.51.100.1
else
    ip address replace 198.51.100.1/32 dev wg-fleet
    wg set wg-fleet private-key /keys/wg.key listen-port 51820 peer "$(cat /keys/peer.pub)" allowed-ips 198.51.100.2/32
    peer=198.51.100.2
fi
ip link set wg-fleet up
ip route replace "$peer/32" dev wg-fleet
exec python -m controller.prototype.service "$role"
