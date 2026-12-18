"""Eligible exits for the independent DoH switch. No changes to NodeCircle state."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from urllib.parse import urlsplit

from sqlmodel import select

from app.core import circle_filters as cf, dns_policy as policy
from app.core.config_gen import _MAX_CHAIN_DEPTH, _apply_fragment, _build_outbound, dns_node_dialable
from app.core.endpoints import endpoint_assigned_node_ids
from app.models import Node, NodeCircle, Subscription


@dataclass(frozen=True)
class Exit:
    id: int
    name: str = field(compare=False)
    outbounds: list[dict] = field(repr=False)


@dataclass
class Plan:
    source: str
    primary: int | None
    servers: tuple[str, ...] = field(repr=False)
    candidates: list[Exit]


def servers(opts: dict) -> tuple[str, ...]:
    urls = tuple(policy.upstreams(opts))
    if opts.get("dns_mode") != "doh" or not urls:
        raise ValueError("Automatic DNS selection requires DoH")
    for url in urls:
        u = urlsplit(url)
        if (u.scheme != "https" or not u.hostname or u.username is not None
                or u.port == 0 or policy.local_resolver(url) or u.fragment):
            raise ValueError("Choose public HTTPS resolvers for automatic DNS")
        try:
            ip = ip_address(u.hostname)
        except ValueError:
            continue
        if not ip.is_global:
            raise ValueError("Choose public HTTPS resolvers for automatic DNS")
    return urls


def _speed(node: Node, now: datetime) -> float | None:
    when = node.speed_tested_at
    if when and when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    if when and timedelta(0) <= now - when <= timedelta(days=1):
        return node.speed_mbps or None
    return None


def _exit(node: Node, available: dict[int, Node], opts: dict) -> Exit | None:
    # Validate the complete chain before building it. Never shorten a broken chain
    # or open a second WireGuard peer with the same keys as the main process.
    chain = []
    hop: Node | None = node
    while True:
        if hop is None or hop.protocol == "wireguard" or len(chain) > _MAX_CHAIN_DEPTH:
            return None
        chain.append(hop)
        if not hop.chain_node_id:
            break
        hop = available.get(hop.chain_node_id)
    if not dns_node_dialable(node, chain):
        return None
    outbounds = []
    for hop in reversed(chain):
        ob = _build_outbound(hop)
        if hop.chain_node_id:
            ob.setdefault("streamSettings", {}).setdefault("sockopt", {})["dialerProxy"] = f"node-{hop.chain_node_id}"
        outbounds.append(ob)
    _apply_fragment(outbounds, opts)
    return Exit(node.id, node.name, outbounds)


def rank(opts: dict, nodes: list[Node], subs: set[int], reserved: set[int],
         circle: NodeCircle | None) -> Plan:
    key = policy.pool_key(opts)
    match = policy.POOL.fullmatch(key)
    if not match:
        raise ValueError("Invalid DNS source")
    kind, ref = match[1], int(match[2])
    pin = opts.get("dns_outbound", "")
    primary = int(pin[5:]) if pin.startswith("node-") else None
    result = Plan(key, primary, servers(opts), [])
    available = {n.id: n for n in nodes if n.enabled and n.id not in reserved
                 and (not n.subscription_id or n.subscription_id in subs)}
    now = datetime.now(timezone.utc)
    members = set()
    if kind == "circle" and circle and circle.id == ref and circle.enabled:
        members = cf.parse_ids(circle.node_ids)
        excluded = cf.parse_ids(circle.excluded_node_ids)
        countries = set(cf.parse_list(circle.excluded_countries))
        names = cf.parse_list(circle.excluded_name_parts)
        linked = cf.parse_ids(circle.subscription_ids) or {circle.subscription_id}
    ranked = []
    for nid, n in available.items():
        speed = _speed(n, now)
        if nid != primary:
            if kind == "subscription":
                if n.subscription_id != ref:
                    continue
            elif (not circle or nid not in members
                  or cf.excluded_here(nid, n.country, n.name, excluded, countries, names)
                  or (circle.mode == "speed" and (not n.subscription_id or n.subscription_id not in linked))
                  or (circle.max_latency_ms and n.latency_ms is not None and n.latency_ms > circle.max_latency_ms)
                  or (speed is not None and speed < circle.min_speed_mbps)):
                continue
        ranked.append((nid != primary, -(speed or 0), n.latency_ms if n.latency_ms is not None else float("inf"), nid))
    for *_, nid in sorted(ranked):
        try:
            candidate = _exit(available[nid], available, opts)
        except Exception:
            # One malformed subscription record cannot disable the other exits.
            continue
        if candidate:
            result.candidates.append(candidate)
    return result


async def plan_for(session, opts: dict) -> Plan:
    match = policy.POOL.fullmatch(policy.pool_key(opts))
    if not match:
        raise ValueError("Invalid DNS source")
    circle = await session.get(NodeCircle, int(match[2])) if match[1] == "circle" else None
    subs = set((await session.exec(select(Subscription.id).where(Subscription.enabled == True))).all())  # noqa: E712
    reserved = await endpoint_assigned_node_ids(session)
    nodes = list((await session.exec(select(Node))).all())
    return rank(opts, nodes, subs, reserved, circle)
