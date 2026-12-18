"""Opt-in DoH for the host's public IPv4 resolvers, independent of Docker/Xray."""
from pathlib import Path
import socket
import ssl
import threading
import time

from app.core import host_doh_worker as worker, network_config as host

_UNIT = "pitun-host-doh.service"
_SERVICE = "/etc/systemd/system/" + _UNIT
_PROGRAM = "/usr/local/lib/pitun-host-doh.py"
_POLICY = "/etc/pitun/host-doh.nft"
_TABLE = "pitun_host_doh"
_LOCK = threading.Lock()
_probe_cache: tuple[float, tuple[int, ...]] | None = None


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


def _configured_probe_ports() -> tuple[int, ...]:
    """Only absence or explicit disablement permits the legacy direct resolver."""
    try:
        rules = Path(_POLICY).read_text(encoding="utf-8")
    except FileNotFoundError:
        if not host._can_use_nsenter() or not host.host_path_exists(_SERVICE):
            return ()
        rules = ""

    result = host.host_run(["systemctl", "show", _UNIT, "--property=UnitFileState,ActiveState"],
                           timeout=3, check=True)
    state = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if state.get("UnitFileState") == "disabled" and state.get("ActiveState") == "inactive":
        return ()
    if state.get("ActiveState") != "active":
        raise OSError("System DoH is not running")
    # Use only known local listeners. Never follow an arbitrary destination
    # from a file, or assume a particular public resolver is configured.
    ports = tuple(worker.BASE_PORT + i for i, ip in enumerate(worker.ENDPOINTS)
                  if f"ip daddr {ip} " in rules and f"127.0.0.1:{worker.BASE_PORT + i}" in rules)
    if not ports:
        raise OSError("No configured System DoH listener")
    return ports


def probe_ports() -> tuple[int, ...]:
    """Share one service check across a burst of node probes, outside the event loop."""
    global _probe_cache
    with _LOCK:
        if _probe_cache is None or time.monotonic() >= _probe_cache[0]:
            try:
                ports = _configured_probe_ports()
            except Exception as exc:
                raise OSError("Cannot verify System DoH for DNS probes") from exc
            _probe_cache = (time.monotonic() + 2, ports)
        return _probe_cache[1]


def _write(path: str, content: str) -> None:
    host.host_run(["tee", path + ".new"], input_data=content, check=True)
    host.host_run(["chmod", "0644", path + ".new"], check=True)
    host.host_run(["mv", "-f", path + ".new", path], check=True)


def _disable() -> None:
    from app.core.leak_guard import _nft
    host.host_run(["systemctl", "disable", "--now", _UNIT], check=True)
    _nft("-f", "-", script=f"add table ip {_TABLE}\ndelete table ip {_TABLE}\n")


def apply(enabled: bool) -> dict:
    global _probe_cache
    from app.api.dns import _build_dns_a_query, _parse_dns_a_records
    from app.core.leak_guard import _nft
    if not host._can_use_nsenter() or not all(host.host_path_exists(p) for p in
            ("/run/systemd/system", "/usr/bin/python3", "/usr/sbin/nft")):
        raise RuntimeError("Host services unavailable")
    with _LOCK:
        _probe_cache = None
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
