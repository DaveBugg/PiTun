#!/bin/bash
set -euo pipefail
umask 077
cd /state
export FLEET_CA_CERT=/state/group.crt FLEET_CA_KEY=/state/group.key
if [[ ! -s group.crt ]]; then
    openssl ecparam -name prime256v1 -genkey -noout -out group.key
    openssl req -new -x509 -days 3650 -key group.key -subj /CN=PiTun-Group-CA -addext basicConstraints=critical,CA:TRUE,pathlen:0 -out group.crt.new
    mv group.crt.new group.crt
fi
if [[ ! -s endpoint.crt ]] || ! openssl x509 -in endpoint.crt -checkend 86400 -noout; then
    openssl ecparam -name prime256v1 -genkey -noout -out endpoint.key
    openssl req -new -key endpoint.key -subj /CN=controller -out endpoint.csr
    openssl x509 -req -in endpoint.csr -CA group.crt -CAkey group.key -CAcreateserial -days 365 -extfile <(printf 'subjectAltName=%s\nextendedKeyUsage=serverAuth\n' "$FLEET_SAN") -out endpoint.crt.new
    mv endpoint.crt.new endpoint.crt
fi
[[ -s policy.key ]] || openssl genpkey -algorithm ED25519 -out policy.key
export FLEET_POLICY_PUBLIC_KEY=$(openssl pkey -in policy.key -pubout -outform DER | tail -c 32 | base64 -w0)
[[ -s hub.key ]] || wg genkey > hub.key
ip link show wg-fleet >/dev/null 2>&1 || ip link add wg-fleet type wireguard
ip address replace "$FLEET_HUB/32" dev wg-fleet
wg set wg-fleet private-key hub.key listen-port 51820
if nft list table inet pitun_group >/dev/null 2>&1; then nft delete table inet pitun_group; fi
nft -f - <<< 'table inet pitun_group { chain guard { type filter hook prerouting priority -175; policy accept; iifname "wg-fleet" ct state established,related accept; iifname "wg-fleet" drop; }; }'
ip link set wg-fleet up
mkdir -p /run/pitun-group/boxes
chmod 755 /run/pitun-group /run/pitun-group/boxes
python -m controller.managed.runtime init
nginx -c /srv/controller/managed/nginx.conf
umask 007
exec python -m uvicorn controller.managed.runtime:app --uds /run/pitun-group/access.sock --no-access-log
