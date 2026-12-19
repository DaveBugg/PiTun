"""Read-only IPv4 inventory for the first-run network wizard."""

from __future__ import annotations

import ipaddress
import json
import logging
import subprocess

from cryptography import x509

from app.core import network_config as nc

logger = logging.getLogger(__name__)


def _panel_ips() -> list[str] | None:
    """Only the public panel leaf is relevant. Recovery has its own certificate."""
    try:
        pem = nc.host_read_file("/etc/pitun/certs/pitun.crt")
        if not pem:
            return None
        cert = x509.load_pem_x509_certificate(pem.encode())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        return sorted(str(ip) for ip in san.value.get_values_for_type(x509.IPAddress)
                      if isinstance(ip, ipaddress.IPv4Address))
    except x509.ExtensionNotFound:
        return []
    except (OSError, ValueError, subprocess.SubprocessError, x509.DuplicateExtension):
        return None


def _ip_rows(*args: str) -> list[dict]:
    result = nc.host_run(["ip", "-j", "-4", *args], timeout=5)
    if result.returncode:
        raise ValueError("IPv4 inventory unavailable")
    rows = json.loads(result.stdout)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Invalid IPv4 inventory")
    return rows


def setup_inventory() -> dict | None:
    """Include virtual links, secondary addresses and policy routes.

    Preserve device ownership so a connected route for LAN won't be treated
    as a second LAN. An incomplete scan must never imply a free subnet.
    """
    try:
        entries: set[tuple[str, str, str]] = set()
        for link in _ip_rows("addr", "show"):
            for info in link.get("addr_info", []):
                if info["family"] == "inet":
                    addr = ipaddress.IPv4Interface(f"{info['local']}/{info['prefixlen']}")
                    entries.add(("address", link["ifname"], str(addr)))
        for route in _ip_rows("route", "show", "table", "all"):
            # Ignore local/broadcast duplicates and the catch-all TPROXY route.
            if route.get("type", "unicast") in ("broadcast", "local", "multicast"):
                continue
            dst = route["dst"]
            if dst == "default":
                continue
            net = ipaddress.IPv4Network(dst, strict=False)
            if net.prefixlen:
                entries.add(("route", route.get("dev", ""), str(net)))
        profiles = nc.ethernet_profiles()
        if profiles is None:
            return None
        for profile in profiles:
            for value in profile.get("ipv4.addresses", "").split(","):
                if value.strip():
                    addr = ipaddress.IPv4Interface(value.strip())
                    entries.add(("saved", profile.get("connection.interface-name", ""), str(addr)))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        logger.warning("Network setup could not inspect all IPv4 networks")
        return None

    return {
        "networks": [{"source": source, "device": dev, "cidr": cidr}
                     for source, dev, cidr in sorted(entries)],
        "panel_ips": _panel_ips(),
    }
