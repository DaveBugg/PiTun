import base64
import ipaddress
import os
from pathlib import Path
import re
import tempfile


def address(value):
    ip = ipaddress.IPv4Interface(value)
    if (ip.network.prefixlen != 32 or ip.ip.is_loopback or ip.ip.is_multicast
            or ip.ip.is_unspecified or ip.ip.is_link_local):
        raise ValueError("Expected a unicast overlay /32")
    return str(ip.ip)


def key(value):
    raw = base64.b64decode(value, validate=True)
    if len(raw) != 32 or not any(raw) or base64.b64encode(raw).decode() != value:
        raise ValueError("Invalid WireGuard key")
    return value


def endpoint(value):
    host, sep, port = value.rpartition(":")
    if not sep or not re.fullmatch(r"[a-zA-Z0-9.-]+", host) or not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("Expected a DNS name or IPv4 address and UDP port")
    return value


def config_header(private, local, rule):
    # Match the inner packet before Docker's DNAT and PiTun's TPROXY chains.
    return [
        "[Interface]", f"Address = {local}/32", f"PrivateKey = {key(private)}",
        "PreUp = nft -f - <<< 'add table inet pitun_fleet; delete table inet pitun_fleet; "
        "table inet pitun_fleet { chain ingress { type filter hook prerouting priority -175; policy accept; "
        + rule + ' iifname "%i" drop; }; }\'',
        "PostDown = nft delete table inet pitun_fleet",
    ]


def write_config(path: Path, lines):
    if path.name != "wg-fleet.conf":
        raise ValueError("Use the dedicated wg-fleet.conf filename")
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="ascii", newline="\n", delete=False) as out:
        temp = Path(out.name)
        try:
            out.write("\n".join(lines) + "\n")
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
