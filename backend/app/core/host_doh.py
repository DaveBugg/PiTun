"""Opt-in DoH for the host's public IPv4 resolvers, independent of Docker/Xray."""
from pathlib import Path
import socket
import ssl
import threading

from app.core import host_doh_worker as worker, network_config as host

_UNIT = "pitun-host-doh.service"
_SERVICE = "/etc/systemd/system/" + _UNIT
_PROGRAM = "/usr/local/lib/pitun-host-doh.py"
_POLICY = "/etc/pitun/host-doh.nft"
_TABLE = "pitun_host_doh"
_LOCK = threading.Lock()


def policy(ips: list[str]) -> str:
    lines = [f"add table ip {_TABLE}", f"delete table ip {_TABLE}",
             f"table ip {_TABLE} {{", "chain dns {", "type nat hook output priority -170; policy accept;"]
    for ip in ips:
        port = worker.BASE_PORT + worker.ENDPOINTS.index(ip)
        lines.append(f"meta mark != 255 ip daddr {ip} meta l4proto {{ tcp, udp }} th dport 53 "
                     f"counter dnat to 127.0.0.1:{port}")
    return "\n".join([*lines, "}", "}", ""])


def service(ips: list[str]) -> str:
    if not ips or not set(ips).issubset(worker.ENDPOINTS):
        raise ValueError("Unsupported resolver")
    return f"""[Unit]
Description=PiTun independent host DoH resolver
After=network.target nftables.service
[Service]
Type=notify
ExecStart=/usr/bin/python3 -I {_PROGRAM} {' '.join(ips)}
ExecStartPost=+/usr/sbin/nft -f {_POLICY}
DynamicUser=yes
AmbientCapabilities=CAP_NET_RAW
CapabilityBoundingSet=CAP_NET_RAW
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
RestrictAddressFamilies=AF_INET AF_UNIX AF_NETLINK
Restart=on-failure
RestartSec=2
TimeoutStartSec=5
[Install]
WantedBy=multi-user.target
"""


def status() -> dict:
    from app.core.leak_guard import dns_audit, _nft
    audit = dns_audit()
    resolvers = set(audit["host"] or []) | set(audit["container"] or [])
    eligible = sorted(resolvers.intersection(worker.ENDPOINTS))
    installed = host.host_path_exists(_SERVICE)
    rules = ""
    if installed:
        if f"table ip {_TABLE}" in _nft("list", "tables").splitlines():
            rules = _nft("list", "table", "ip", _TABLE)
    enabled = installed and (bool(rules) or host.host_systemctl_is_active(_UNIT))
    active = enabled and host.host_systemctl_is_active(_UNIT)
    protected = [ip for ip in eligible if active and f"ip daddr {ip} " in rules]
    return {"enabled": enabled, "protected": protected, "eligible": eligible,
            "other": sorted(resolvers.difference(eligible))}


def _write(path: str, content: str) -> None:
    host.host_run(["tee", path + ".new"], input_data=content, check=True)
    host.host_run(["chmod", "0644", path + ".new"], check=True)
    host.host_run(["mv", "-f", path + ".new", path], check=True)


def _disable() -> None:
    from app.core.leak_guard import _nft
    host.host_run(["systemctl", "disable", "--now", _UNIT], check=True)
    _nft("-f", "-", script=f"add table ip {_TABLE}\ndelete table ip {_TABLE}\n")


def apply(enabled: bool) -> dict:
    from app.api.dns import _build_dns_a_query, _parse_dns_a_records
    from app.core.leak_guard import _nft
    if not host._can_use_nsenter() or not all(host.host_path_exists(p) for p in
            ("/run/systemd/system", "/usr/bin/python3", "/usr/sbin/nft")):
        raise RuntimeError("Host services unavailable")
    with _LOCK:
        state = status()
        if not enabled:
            if host.host_path_exists(_SERVICE):
                _disable()
            return status()
        if state["enabled"]:
            return state
        ips = state["eligible"]
        if not ips:
            raise ValueError("No supported resolver")
        query = _build_dns_a_query("example.com", b"\x17\x53")
        ctx = ssl.create_default_context()
        for ip in ips:
            if not _parse_dns_a_records(worker.exchange(ip, query, ctx), query[:2]):
                raise RuntimeError("Resolver did not answer over HTTPS")
        _nft("-c", "-f", "-", script=policy(ips))
        host.host_run(["mkdir", "-p", "/usr/local/lib", "/etc/pitun"], check=True)
        _write(_PROGRAM, Path(worker.__file__).read_text(encoding="utf-8"))
        _write(_POLICY, policy(ips))
        _write(_SERVICE, service(ips))
        host.host_run(["systemctl", "daemon-reload"], check=True)
        try:
            host.host_run(["systemctl", "enable", "--now", _UNIT], check=True, timeout=12)
            current = status()
            if current["protected"] != ips:
                raise RuntimeError("Missing host DNS rules")
            for ip in ips:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                    client.settimeout(4)
                    client.connect((ip, 53))
                    client.send(query)
                    if not _parse_dns_a_records(client.recv(65535), query[:2]):
                        raise RuntimeError("No DNS answer")
            return current
        except Exception:
            _disable()
            raise
