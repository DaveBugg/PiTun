"""Translate LAN MAC matches to dedicated transparent inbounds shared by nft and Xray."""
from dataclasses import dataclass

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.config import settings
from app.core.rule_values import split_values, value_ok
from app.models import ProxyEndpoint, RoutingRule


PORT_MIN = 65000
PORT_MAX = 65499


def normalize_mac(mac: str) -> str:
    return mac.strip().lower().replace("-", ":")


@dataclass
class MacPath:
    rule: RoutingRule
    set_id: int | None
    port: int
    macs: list[str]

    @property
    def tag(self) -> str:
        return f"tproxy-mac-{self.port}"


class MacRouting:
    """Keep the original set context even when a global MAC rule applies."""

    @classmethod
    async def load(cls, session: AsyncSession, rules: list[RoutingRule],
                   members: dict[int, list[str]], settings_map: dict[str, str]) -> "MacRouting":
        # Include stopped endpoints so starting one later cannot steal a MAC listener.
        occupied = set()
        if any(r.enabled and r.rule_type == "mac" and r.action != "direct" for r in rules):
            occupied.update((await session.exec(select(ProxyEndpoint.socks_port))).all())
        return cls(rules, members, settings_map, occupied)

    def __init__(self, rules: list[RoutingRule], members: dict[int, list[str]],
                 settings_map: dict[str, str] | None = None, occupied: set[int] | None = None):
        reserved = set(occupied or ())
        for key in ("tproxy_port_tcp", "tproxy_port_udp", "dns_port", "socks_port", "http_port"):
            port = str((settings_map or {}).get(key, getattr(settings, key)))
            if port.isdecimal():
                reserved.add(int(port))
        reserved.update((settings.xray_api_port, settings.dns_switch_port))
        ports = (p for p in range(PORT_MAX, PORT_MIN - 1, -1) if p not in reserved)
        self.bypass: dict[str, RoutingRule] = {}
        self.paths: list[MacPath] = []
        membership = {normalize_mac(mac): sid for sid, macs in members.items() for mac in macs}
        seen: set[str] = set()
        ordered = sorted(
            (r for r in rules if r.enabled and r.rule_type == "mac"),
            key=lambda r: (r.routing_set_id is None, r.order, r.id or 0),
        )
        for rule in ordered:
            groups: dict[int | None, list[str]] = {}
            for value in split_values(rule.match_value):
                mac = normalize_mac(value)
                if mac in seen or not value_ok("mac", mac):
                    continue
                sid = membership.get(mac)
                if rule.routing_set_id is not None and rule.routing_set_id != sid:
                    continue
                seen.add(mac)
                if rule.action == "direct":
                    self.bypass[mac] = rule
                else:
                    groups.setdefault(sid, []).append(mac)
            for sid, macs in groups.items():
                port = next(ports, None)
                if port is None:
                    raise ValueError("Too many distinct MAC routes")
                self.paths.append(MacPath(rule, sid, port, macs))

    def tag_for(self, mac: str, set_id: int | None) -> str | None:
        for path in self.paths:
            if normalize_mac(mac) in path.macs:
                return path.tag
        return f"tproxy-set-{set_id}" if set_id is not None else None
