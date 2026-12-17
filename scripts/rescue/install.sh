#!/usr/bin/env bash
# Install outside the application tree. An interrupted application upgrade
# must not remove the watchdog or its static files.
set -euo pipefail
umask 077
root=$(realpath -e -- "$1")
src=$(cd "$(dirname "$0")" && pwd)
dst=/usr/local/lib/pitun-rescue
state=/var/lib/pitun-rescue
unit=/etc/systemd/system/pitun-rescue.service
[[ "$EUID" == 0 && "$root" =~ ^/[a-zA-Z0-9._/-]+$ && -f "$root/docker-compose.yml" ]]
for tool in systemctl python3 openssl ip nft useradd; do
    command -v "$tool" >/dev/null || { echo "Recovery requires $tool" >&2; exit 1; }
done
python3 -I -c 'import ssl, sqlite3, sys; assert sys.version_info >= (3, 9)'
if ! getent passwd pitun-rescue >/dev/null; then
    useradd --system --no-create-home --user-group --home-dir /nonexistent --shell /usr/sbin/nologin pitun-rescue
fi
[[ "$(id -u pitun-rescue)" != 0 && "$(id -g pitun-rescue)" != 0 ]]
install -d -o root -g root -m 755 "$dst"
install -d -o root -g root -m 700 "$state"
install -d -o root -g root -m 755 /etc/pitun/rescue-web
if [[ ! -s "$state/access.key" ]]; then
    python3 -I -c 'import secrets; print(secrets.token_urlsafe(24))' > "$state/access.key.new"
    mv "$state/access.key.new" "$state/access.key"
fi
chmod 600 "$state/access.key"
printf '%s\n' "$root" > "$state/install-dir"
for file in host.py web.py index.html rescue.css rescue.js; do
    install -o root -g root -m 644 "$src/$file" "$dst/$file.new"
    mv "$dst/$file.new" "$dst/$file"
done
cat > "$unit.new" <<EOF
[Unit]
Description=PiTun Recovery on the host
After=network.target
StartLimitIntervalSec=0

[Service]
Type=simple
ExecStart=/usr/bin/python3 -I -B $dst/host.py
ExecStopPost=-/usr/sbin/nft 'add table ip pitun_rescue; delete table ip pitun_rescue'
Restart=always
RestartSec=5
TimeoutStopSec=15
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
PrivateDevices=true
ProtectSystem=strict
ProtectHome=true
ProtectKernelTunables=true
ProtectControlGroups=true
ReadWritePaths=$state /run/lock -$root/data /etc/pitun/rescue-web
RestrictAddressFamilies=AF_UNIX AF_INET AF_NETLINK
RestrictSUIDSGID=true
LockPersonality=true
MemoryMax=128M
TasksMax=64

[Install]
WantedBy=multi-user.target
EOF
chmod 644 "$unit.new"
mv "$unit.new" "$unit"
systemctl daemon-reload
systemctl enable pitun-rescue.service
systemctl restart pitun-rescue.service
echo "PiTun Recovery installed. Keep the offline access key from $state/access.key in a safe place."
if [[ -t 1 && -t 0 ]]; then
    printf 'Private recovery key for this box (store offline): '
    cat "$state/access.key"
fi
