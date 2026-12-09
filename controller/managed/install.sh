#!/bin/bash
set -euo pipefail
umask 077
source_dir=$1
export LC_ALL=C
stage="checking ownership and ports"
trap 'rc=$?; printf "Failed while %s (exit %s, install.sh line %s)\n" "$stage" "$rc" "$LINENO" >&2' ERR
require_free_host() {
    local status
    status=$(bash "$source_dir/prepare.sh" group-status) || exit 34
    case "$status" in free) ;; present) exit 31 ;; *) exit 34 ;; esac
}
require_free_host
root=/opt/pitun-managed-group
mkdir -p -m 700 "$root"
cd "$root"
exec 9>>.install-lock
flock -w 15 9
require_free_host
for port in $(cat "$source_dir/tcp-ports"); do [[ -z $(ss -H -ltn "sport = :$port") ]] || exit 32; done
port=$(cat "$source_dir/udp-port")
[[ -z $(ss -H -lun "sport = :$port") ]] || exit 32
if [[ "$3" != enable ]]; then ufw status | grep "^Status: active" >/dev/null || exit 33; fi
stage="preparing VPS packages, firewall and services"
echo "$stage" >&2
bash "$source_dir/prepare.sh" harden "$2" "$3" >&2
ufw status | grep "^Status: active" >/dev/null || exit 33
if [[ ! -f state/owner.json ]]; then
    install -d -m 700 state
    install -m 600 "$source_dir/owner.json" state/owner.new
    mv state/owner.new state/owner.json
fi
if [[ ! -s db-password ]]; then openssl rand -hex 32 >db-password.new; mv db-password.new db-password; fi
cp -r "$source_dir/controller" "$source_dir/backend" "$source_dir/Dockerfile" "$source_dir/requirements.txt" "$source_dir/compose.yml" .
cp "$source_dir/settings" .env.new
printf 'DB_PASSWORD=%s\n' "$(cat db-password)" >>.env.new
mv .env.new .env
# Keep private state and the database password out of the image and build context.
printf '*\n!controller/\n!controller/**\n!backend/\n!backend/**\n!requirements.txt\n!Dockerfile\n' > .dockerignore
stage="building and starting controller, database, WireGuard and WSS"
echo "$stage" >&2
BUILDKIT_PROGRESS=plain docker compose up -d --build >&2
stage="waiting for the controller socket"
echo "$stage" >&2
for attempt in $(seq 1 60); do
    if docker compose exec -T group test -S /run/pitun-group/access.sock; then break; fi
    sleep 2
done
docker compose exec -T group test -S /run/pitun-group/access.sock
for port in $(cat "$source_dir/tcp-ports"); do ufw allow "$port/tcp" comment pitun-group >/dev/null; done
ufw allow "$(cat "$source_dir/udp-port")/udp" comment pitun-group >/dev/null
stage="registering the administrator box"
echo "$stage" >&2
# stdout is the private enrollment response. Keep bootstrap tracebacks out of the public console.
docker compose exec -T group python -m controller.managed.runtime bootstrap 2>/dev/null
