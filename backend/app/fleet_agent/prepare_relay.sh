#!/bin/bash
# Invoked over pinned SSH by the local PiTun administrator. No input from remote panels.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive LC_ALL=C
export PATH="$PATH:/usr/sbin:/sbin"
action=$1
shift
root() { if (( EUID == 0 )); then "$@"; else sudo -n "$@"; fi; }
group_status() {
    local dir=/opt/pitun-managed-group files resources kind
    local -a args
    root true || return 1
    if root test -e "$dir"; then
      files=$(root find "$dir" -mindepth 1 -maxdepth 1 ! -name .install-lock -print -quit) || return 1
      if [[ -n "$files" ]]; then echo present; return; fi
    fi
    if command -v docker >/dev/null; then
      for kind in container volume network; do
        args=(ls -q --filter label=com.docker.compose.project=pitun-managed-group)
        if [[ "$kind" == container ]]; then args+=(-a); fi
        resources=$(root docker "$kind" "${args[@]}") || return 1
        if [[ -n "$resources" ]]; then echo present; return; fi
      done
    fi
    echo free
}
case "$action" in
  group-status)
    group_status
    ;;
  inspect)
    status=$(group_status) || exit 34
    printf 'PiTun group: %s\n' "$status"
    command -v apt-get >/dev/null
    printf "SSH user: %s\n" "$(id -un)"
    root true
    docker compose version || echo "Docker Compose installation required"
    command -v ufw >/dev/null && root ufw status || true
    printf 'fail2ban: '
    systemctl is-active fail2ban || true
    ss -H -lntu | awk '{print $1, $5}' | sed -n '1,100p'
    ;;
  harden)
    ssh_port=$1
    [[ "$ssh_port" =~ ^[0-9]+$ ]]
    root apt-get update -qq
    # Debian starts fail2ban in the package post-install step, including on journal-only hosts.
    root install -d -m 755 /etc/fail2ban/jail.d
    printf '[sshd]\nenabled = true\nbackend = systemd\nport = %s\n' "$ssh_port" | root tee /etc/fail2ban/jail.d/pitun-group-sshd.local >/dev/null
    root apt-get install -y --no-install-recommends ufw fail2ban logrotate python3-systemd wireguard-tools iproute2 openssl
    root systemctl enable --now logrotate.timer
    root ufw allow "$ssh_port/tcp" comment pitun-group-ssh
    if [[ "$2" == enable ]] && ! root ufw status | grep '^Status: active' >/dev/null; then
      # Existing sites and published applications need an explicit firewall review first.
      root ufw --force enable
    fi
    echo 'Configuring fail2ban for the SSH journal'
    root fail2ban-client -t
    root systemctl enable --now fail2ban
    for attempt in $(seq 1 30); do
      if root fail2ban-client ping >/dev/null 2>&1; then break; fi
      sleep 1
    done
    root fail2ban-client ping
    root fail2ban-client reload
    root fail2ban-client status sshd >/dev/null
    if ! root docker compose version >/dev/null 2>&1; then
      if apt-cache show docker-compose-v2 >/dev/null 2>&1; then
        root apt-get install -y --no-remove docker.io docker-compose-v2
      else
        if ! apt-cache show docker-compose-plugin >/dev/null 2>&1; then
          . /etc/os-release
          case "$ID" in debian|ubuntu) ;; *) exit 2 ;; esac
          [[ "$VERSION_CODENAME" =~ ^[a-z]+$ ]]
          root apt-get install -y --no-install-recommends ca-certificates curl
          root install -d -m 755 /etc/apt/keyrings
          scratch=$(mktemp -d)
          trap 'rm -rf -- "$scratch"' EXIT
          curl -fsSL "https://download.docker.com/linux/$ID/gpg" -o "$scratch/docker.asc"
          root install -m 644 "$scratch/docker.asc" /etc/apt/keyrings/pitun-docker.asc
          printf 'deb [arch=%s signed-by=/etc/apt/keyrings/pitun-docker.asc] https://download.docker.com/linux/%s %s stable\n' \
            "$(dpkg --print-architecture)" "$ID" "$VERSION_CODENAME" | root tee /etc/apt/sources.list.d/pitun-group-docker.list >/dev/null
          root apt-get update -qq
        fi
        if command -v docker >/dev/null; then
          # Install only the CLI plugin on hosts that already run other Docker workloads.
          ( work=$(mktemp -d); trap 'rm -rf -- "$work"' EXIT; cd "$work"
            apt-get download docker-compose-plugin
            dpkg-deb -x ./*.deb contents
            plugin=$(find contents -type f -name docker-compose -print -quit)
            root install -D -m 755 "$plugin" /usr/local/lib/docker/cli-plugins/docker-compose )
        else
          root apt-get install -y --no-remove docker-ce docker-ce-cli containerd.io docker-compose-plugin
        fi
      fi
    fi
    root docker compose version >/dev/null
    root systemctl enable --now docker
    ;;
  *) exit 2 ;;
esac
