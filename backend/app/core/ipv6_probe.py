"""Local IPv6 evidence only. No public 'what is my IP' service or DNS lookup."""
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network
import json
import socket
import struct
import subprocess
import threading
import time

from app.core import ipv6
from app.core.network_config import host_run, read_interface_address

_GUA = IPv6Network("2000::/3")
_ALL_ROUTERS = IPv6Address("ff02::2").packed
_ALL_NODES = IPv6Address("ff02::1").packed
_ETH_IPV6 = 0x86DD
_probe_lock = threading.Lock()
_recent: dict[str, tuple[float, dict]] = {}


def _checksum(src: bytes, dst: bytes, payload: bytes) -> int:
    data = src + dst + struct.pack("!II", len(payload), 58) + payload
    total = sum(word for word, in struct.iter_unpack("!H", data))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF


def _solicitation() -> bytes:
    # RFC 4861 §4.1: a host without an address uses :: and no link-layer option.
    source = bytes(16)
    check = _checksum(source, _ALL_ROUTERS, struct.pack("!BBHI", 133, 0, 0, 0))
    header = struct.pack("!IHBB16s16s", 6 << 28, 8, 58, 255, source, _ALL_ROUTERS)
    return header + struct.pack("!BBHI", 133, 0, check, 0)


def parse_advertisement(packet: bytes) -> dict | None:
    """Accept only complete on-link ICMPv6 RAs and live RFC 8106 options."""
    if len(packet) < 56 or packet[0] >> 4 != 6 or packet[6:8] != b"\x3a\xff":
        return None
    size = int.from_bytes(packet[4:6], "big")
    src, dst = packet[8:24], packet[24:40]
    msg = packet[40:40 + size]
    if (size < 16 or len(msg) != size or size % 8 or msg[:2] != b"\x86\x00"
            or not IPv6Address(src).is_link_local or dst != _ALL_NODES
            or _checksum(src, dst, msg)):
        return None
    dns = set()
    prefixes = set()
    offset = 16
    while offset < size:
        kind, units = msg[offset:offset + 2]
        end = offset + units * 8
        if not units or end > size:
            return None
        option = msg[offset:end]
        lifetime = int.from_bytes(option[4:8], "big")
        if kind == 25 and lifetime and units >= 3 and units % 2:
            for i in range(8, len(option), 16):
                address = IPv6Address(option[i:i + 16])
                if not (address.is_unspecified or address.is_multicast or address.is_loopback):
                    dns.add(str(address))
        if kind == 3 and units == 4 and lifetime and option[3] & 0x40 and option[2] == 64:
            address = IPv6Address(option[16:32])
            if address in _GUA:
                prefixes.add(str(IPv6Network((address, 64), strict=False)))
        offset = end
    return {"source": str(IPv6Address(src)), "gateway": bool(int.from_bytes(msg[6:8], "big")),
            "dhcpv6": bool(msg[5] & 0xC0), "dns": sorted(dns), "prefixes": sorted(prefixes)}


def _listen(link: str) -> list[dict]:
    # IP sockets cannot observe RAs if IPv6 is disabled on the box. Subscribe
    # only to the all-nodes multicast MAC on this LAN, never promiscuous mode.
    index = socket.if_nametoindex(link)
    with socket.socket(getattr(socket, "AF_PACKET"), socket.SOCK_DGRAM, 0) as sock:
        sock.bind((link, _ETH_IPV6))
        membership = struct.pack("=IHH8s", index, 0, 6, b"\x33\x33\x00\x00\x00\x01")
        sock.setsockopt(263, 1, membership)  # SOL_PACKET, PACKET_ADD_MEMBERSHIP
        sock.sendto(_solicitation(), (link, _ETH_IPV6, 0, 0, b"\x33\x33\x00\x00\x00\x02"))
        deadline = time.monotonic() + 1.5
        replies = {}
        while (remaining := deadline - time.monotonic()) > 0 and len(replies) < 8:
            sock.settimeout(remaining)
            try:
                packet = sock.recv(4096)
            except TimeoutError:
                break
            ra = parse_advertisement(packet)
            if ra:
                replies[ra["source"]] = ra
        return list(replies.values())


def _lan(link: str) -> dict:
    if not link or link in {"lo", "all", "default"} or link not in ipv6.flags():
        return {"interface": link, "status": "unavailable", "routers": []}
    with _probe_lock:
        for key, (stamp, _) in list(_recent.items()):
            if time.monotonic() - stamp >= 3:
                del _recent[key]
        if link in _recent:
            return _recent[link][1]
        try:
            replies = _listen(link)
            status = "observed" if replies else "quiet"
        except (OSError, AttributeError, ValueError):
            replies, status = [], "unavailable"
        result = {"interface": link, "status": status, "routers": replies}
        _recent[link] = (time.monotonic(), result)
        return result


def _private_uplink(settings: dict) -> str:
    link = settings.get("wan_interface", "")
    if (settings.get("operating_mode") != "router" or not link or link == ipv6.lan_link(settings)
            or settings.get("wan_mode") == "pppoe"):
        return ""
    address, _ = read_interface_address(link)
    if address and any(IPv4Address(address) in IPv4Network(net)
                       for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        return link
    return ""


def inspect_uplink(settings: dict) -> dict:
    return _lan(_private_uplink(settings))


def _ip(*args: str) -> list[dict]:
    return json.loads(host_run(["ip", "-j", "-6", *args], timeout=2, check=True).stdout)


def inspect(settings: dict) -> dict:
    lan = _lan(ipv6.lan_link(settings))
    flags = ipv6.flags()
    try:
        routes = _ip("route", "show", "table", "all", "default")
        gateways = sorted({r["dev"] for r in routes if r.get("dev")
                           and r.get("type", "unicast") == "unicast"
                           and "linkdown" not in r.get("flags", [])})
        public = sorted({i["ifname"] for i in _ip("addr", "show", "up")
                         for addr in i.get("addr_info", []) if IPv6Address(addr["local"]) in _GUA
                         and not addr.get("tentative") and not addr.get("dadfailed")})
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        gateways = public = None
    return {
        "requested": ipv6.requested(settings), "disabled": ipv6.effective(flags),
        "enabled_links": sorted(k for k, v in flags.items() if v == "0" and k not in {"all", "default"}),
        "new_links_disabled": flags.get("default") == "1" if "default" in flags else None,
        "profile_errors": ipv6.profile_errors(),
        "private_uplink": _private_uplink(settings),
        "default_routes": gateways, "public_links": public, "lan": lan,
    }
