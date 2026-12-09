#!/bin/bash
# Provision an empty dedicated hub. Members are enrolled separately.
set -euo pipefail
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077
port=$1
hub=$2
[[ $port =~ ^[0-9]+$ && $hub =~ ^[0-9.]+$ ]]
for tool in wg wg-quick nft ufw flock ip ss systemctl; do command -v "$tool" >/dev/null; done
state=/etc/pitun-group/relay
config=/etc/wireguard/wg-fleet.conf
install -d -m 700 "$state"
exec 9>"$state/lock"
flock -w 15 9
managed=false
if [[ -L $config && $(readlink "$config") == "$state/wg-fleet.conf" ]]; then managed=true; fi
if [[ -f $state/ready ]]; then
    [[ $managed == true && $(cat "$state/ready") == "$hub $port" ]] || exit 20
    # Return the identity without modifying a running hub or any existing peers.
    systemctl is-active --quiet wg-quick@wg-fleet || exit 26
    wg show wg-fleet public-key
    exit 0
fi
if [[ -f $state/pending && $(cat "$state/pending") != "$hub $port" ]]; then exit 20; fi
if [[ $managed == false ]]; then
    # Refuse to take over another service or route.
    [[ ! -e $config && ! -L $config ]] || exit 21
    if ip link show wg-fleet >/dev/null 2>&1 || nft list table inet pitun_fleet >/dev/null 2>&1; then exit 21; fi
    if [[ -n $(ss -H -lun "sport = :$port") ]]; then exit 22; fi
    if [[ -n $(ip -4 route show table all match "$hub/32" | awk '$1 != "default" && $1 != "0.0.0.0/0"') ]]; then exit 23; fi
fi
ufw status | grep '^Status: active' >/dev/null || exit 24
printf '%s %s\n' "$hub" "$port" > "$state/pending.new"
mv "$state/pending.new" "$state/pending"
if [[ ! -s $state/hub.key ]]; then
    wg genkey > "$state/hub.key.new"
    mv "$state/hub.key.new" "$state/hub.key"
fi
install -d -m 700 /etc/wireguard
temp=$(mktemp "$state/.config-XXXXXX")
# wg-quick runs these hooks using bash. Drop inbound peer traffic except return traffic to this hub.
{
    printf '[Interface]\nAddress = %s/32\nPrivateKey = ' "$hub"
    cat "$state/hub.key"
    printf 'ListenPort = %s\n' "$port"
    printf "PreUp = nft -f - <<< 'add table inet pitun_fleet; table inet pitun_fleet { chain ingress { type filter hook prerouting priority -175; policy accept; iifname \"%%i\" ip daddr %s ct state established,related accept; iifname \"%%i\" drop; }; }'\n" "$hub"
    printf 'PostDown = nft delete table inet pitun_fleet\n'
} > "$temp"
mv "$temp" "$state/wg-fleet.conf"
if [[ $managed == false ]]; then ln -s "$state/wg-fleet.conf" "$config"; fi
rollback() {
    systemctl disable --now wg-quick@wg-fleet >/dev/null 2>&1 || true
    if ip link show wg-fleet >/dev/null 2>&1; then ip link del wg-fleet; fi
    if nft list table inet pitun_fleet >/dev/null 2>&1; then nft delete table inet pitun_fleet; fi
    rm -f "$config"
}
trap rollback EXIT
systemctl enable --now wg-quick@wg-fleet >/dev/null
test "$(wg show wg-fleet listen-port)" = "$port"
public=$(wg show wg-fleet public-key)
ufw allow "$port/udp" comment pitun-group-wireguard >/dev/null
printf '%s %s\n' "$hub" "$port" > "$state/ready.new"
mv "$state/ready.new" "$state/ready"
rm -f "$state/pending"
trap - EXIT
printf '%s\n' "$public"
