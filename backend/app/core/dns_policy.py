"""Shared DNS transport and scope definitions for generation and diagnostics."""
from ipaddress import ip_address, ip_network
import re
from urllib.parse import urlsplit

RU_SERVER = "77.88.8.8"
SWITCH_TAG = "pitun-doh-switch"
POOL = re.compile(r"(circle|subscription)-([1-9][0-9]{0,17})")


def pool_key(settings: dict) -> str:
    primary = (settings.get("dns_outbound") or "").strip()
    if POOL.fullmatch(primary):
        return primary
    if primary.startswith("node-"):
        return (settings.get("dns_failover_pool") or "").strip()
    return ""


RU_DOMAINS = ["domain:ru", "domain:su", "domain:xn--p1ai"]
_LAN = tuple(map(ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")))


def ru_mode(settings: dict) -> str:
    enabled = settings.get("ru_dns_doh", str(settings.get("dns_mode") == "doh"))
    return "doh" if enabled.lower() == "true" else "plain"


def address(host: str, mode: str) -> str:
    host = host.strip()
    if "://" in host or host.lower() in ("localhost", "fakedns"):
        return host
    if mode == "doh":
        return f"https://{host}/dns-query"
    if mode == "dot":
        return f"tcp://{host}:53"
    return host


def transport(addr: str) -> str:
    scheme = addr.lower().split("://")[0]
    if scheme in ("https", "https+local"):
        return "doh"
    if scheme in ("quic", "quic+local"):
        return "doq"
    return "tcp" if scheme == "tcp" else "plain"


def resolver_host(addr: str) -> str:
    """Never include URL credentials, custom paths or tokens in diagnostic output."""
    try:
        return urlsplit(addr if "://" in addr else "//" + addr).hostname or "?"
    except ValueError:
        return "?"


def local_resolver(addr: str) -> bool:
    host = resolver_host(addr)
    if host == "localhost":
        return True
    try:
        ip = ip_address(host)
        return ip.is_loopback or any(ip in net for net in _LAN)
    except ValueError:
        return False


def upstreams(settings: dict) -> dict[str, str]:
    mode = settings.get("dns_mode", "plain")
    result = {}
    for key, default in (("dns_upstream", "8.8.8.8"), ("dns_upstream_secondary", ""), ("dns_fallback", "8.8.8.8")):
        host = (settings.get(key, default) or "").strip()
        if not host:
            continue
        if mode == "doh" and host.startswith("http://"):
            host = "https://" + host[7:]
        addr = address(host, mode)
        if settings.get("dns_outbound", "").startswith("node-") or pool_key(settings):
            addr = addr.replace("https+local://", "https://", 1).replace("quic+local://", "quic://", 1)
        result.setdefault(addr, key)
    return result
