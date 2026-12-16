"""Short-lived Xray source evidence, isolated per log reader."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import socket
import subprocess
from collections import OrderedDict
from dataclasses import dataclass

import psutil
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.xray_failures import _PREFIX, XrayConnectionObserver
from app.models import Device

DEVICE_SETTING = "collect_destination_devices"
_LIMIT = XrayConnectionObserver.MAX_PENDING
_ADDRESS = r"(\[[a-fA-F0-9:.]{1,45}\]|[0-9.]{1,15}):\d{1,5}"
_SOURCE = re.compile(_PREFIX + r"proxy/dokodemo: received request for " + _ADDRESS + r"$")
_ACCESS = re.compile(
    r"^\d{4}/\d\d/\d\d \d\d:\d\d:\d\d(?:\.\d+)? from (?:tcp:|udp:)?" + _ADDRESS
    + r" accepted (tcp:|udp:|//|https?://)(\[[a-fA-F0-9:.]{1,45}\]|[a-zA-Z0-9._-]{1,254})"
    r"(?::(\d{1,5}))?(?:[/?][^\s]*)? "
    r"\[(socks-in|http-in|ep-in|tun-in) (?:->|>>|==>) (node-\d{1,18}|direct|block)\](?: email: .*)?$"
)
_MAC = re.compile(r"(?:[a-f0-9]{2}:){5}[a-f0-9]{2}")
Target = tuple[str, str, str, int]


def _device_key(mac: str) -> str:
    # Device IDs and DHCP addresses can be reused. Keep raw MACs out of buckets.
    return "dev-" + hashlib.blake2s(mac.lower().encode(), digest_size=12).hexdigest()


def _ip(raw: str) -> str | None:
    try:
        addr = ipaddress.ip_address(raw.strip("[]").split("%")[0])
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    if addr.is_unspecified or addr.is_multicast:
        return None
    return "local" if addr.is_loopback else str(addr)


def read_owners() -> dict[str, str]:
    """Passive snapshots only. Never run a LAN scan from a log callback."""
    owners: dict[str, str] = {}
    try:
        proc = subprocess.run(["ip", "-j", "neigh", "show"], capture_output=True,
                              check=True, timeout=2, text=True)
        for row in json.loads(proc.stdout):
            ip = _ip(row.get("dst", ""))
            mac = row.get("lladdr", "").lower()
            if (not ip or not _MAC.fullmatch(mac) or mac == "00:00:00:00:00:00"
                    or set(row.get("state", [])) & {"FAILED", "INCOMPLETE", "NOARP"}):
                continue
            key = _device_key(mac)
            owners[ip] = key if owners.get(ip, key) == key else "unknown"
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    try:
        for entries in psutil.net_if_addrs().values():
            for addr in entries:
                if addr.family in (socket.AF_INET, socket.AF_INET6):
                    ip = _ip(addr.address)
                    if ip:
                        owners[ip] = "local"
    except OSError:
        pass
    return owners


@dataclass(eq=False)
class Client:
    """A pending identity can be referenced by a delayed failure after a flush."""
    ip: str
    owner: str
    saved: str = ""

    def resolve(self, current: dict[str, str]) -> str:
        if not self.saved:
            if self.ip == "local":
                self.saved = "local"
            elif not self.ip:
                self.saved = "unknown"
            else:
                after = current.get(self.ip)
                self.saved = self.owner if self.owner and self.owner == after else "ip:" + self.ip
        return self.saved


@dataclass(eq=False)
class AccessGroup:
    """Explicit proxies lack a shared session ID. Only a unanimous batch is safe."""
    client: Client | None = None
    accepted: int = 0
    attempts: int = 0

    def add(self, source: Client) -> None:
        if not self.accepted:
            self.client = source
        elif self.client is not source:
            self.client = None
        self.accepted += 1

    def resolve(self, current: dict[str, str]) -> str:
        if self.client and self.accepted == self.attempts:
            return self.client.resolve(current)
        return "unknown"


Source = str | Client | AccessGroup


class SourceTracker:
    def __init__(self, endpoint: bool):
        self.endpoint = endpoint
        self.sessions: OrderedDict[str, tuple[float, Client]] = OrderedDict()
        self.addresses: dict[str, Client] = {}
        self.groups: dict[Target, AccessGroup] = {}

    def rotate(self, now: float) -> None:
        self.addresses.clear()
        self.groups.clear()
        while self.sessions and next(iter(self.sessions.values()))[0] < now - XrayConnectionObserver.MAX_AGE:
            self.sessions.popitem(last=False)

    def clear(self) -> None:
        self.sessions.clear()
        self.addresses.clear()
        self.groups.clear()

    def _client(self, raw: str, owners: dict[str, str]) -> Client:
        ip = _ip(raw) or ""
        if ip not in self.addresses and len(self.addresses) >= _LIMIT:
            return Client("", "")
        return self.addresses.setdefault(ip, Client(ip, owners.get(ip, "")))

    def feed(self, text: str, now: float, owners: dict[str, str]) -> None:
        if not self.endpoint and "proxy/dokodemo: received request for " in text:
            seen = _SOURCE.match(text)
            if seen:
                self.sessions.pop(seen[1], None)
                self.sessions[seen[1]] = now, self._client(seen[2], owners)
                if len(self.sessions) > _LIMIT:
                    self.sessions.popitem(last=False)
        elif " accepted " in text:
            line = _ACCESS.match(text)
            if not line:
                return
            raw, scheme, host, port, inbound, route = line.groups()
            if (inbound == "ep-in") != self.endpoint:
                return
            # HTTP CONNECT uses //host:port, plain HTTP includes a URL.
            # Only the authority participates in matching. Never keep a path.
            if scheme.endswith("//") and inbound not in ("http-in", "ep-in"):
                return
            if not port:
                if scheme not in ("http://", "https://"):
                    return
                port = "443" if scheme == "https://" else "80"
            protocol = "udp" if scheme == "udp:" else "tcp"
            target = _ip(host) if host.startswith("[") else host.lower().rstrip(".")
            if not target:
                return
            key = (target, route, protocol, int(port))
            if len(self.groups) < _LIMIT or key in self.groups:
                self.groups.setdefault(key, AccessGroup()).add(self._client(raw, owners))

    def dispatch(self, session: str, now: float, target: Target) -> Source:
        seen = self.sessions.pop(session, None)
        if seen and now - seen[0] <= XrayConnectionObserver.MAX_AGE:
            return seen[1]
        if len(self.groups) >= _LIMIT and target not in self.groups:
            return "unknown"
        group = self.groups.setdefault(target, AccessGroup())
        group.attempts += 1
        return group


async def device_directory(session: AsyncSession) -> dict[str, dict]:
    rows = await session.exec(select(Device.id, Device.name, Device.hostname, Device.mac, Device.ip))
    return {
        _device_key(mac): dict(id=id_, name=name or hostname or "", hostname=hostname, mac=mac, ip=ip)
        for id_, name, hostname, mac, ip in rows
    }
