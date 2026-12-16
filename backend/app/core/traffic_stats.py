"""Read-only snapshot of the main Xray instance. No reverse lookups or peer history."""
from __future__ import annotations

import asyncio
import ipaddress
import json
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone

import psutil
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import domain_stats as ds
from app.core.stats import get_outbound_stats
from app.core.xray import xray_manager
from app.models import ConnectionBucket, DomainStat, Node, Settings

Peer = tuple[str, int]


def _ip(value: str) -> str | None:
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    if addr.is_global and not addr.is_multicast:
        return str(addr)
    return None


def _sockets(pid: int) -> Counter[Peer] | None:
    try:
        connections = psutil.Process(pid).net_connections(kind="tcp")
    except (psutil.Error, OSError):
        return None
    peers: Counter[Peer] = Counter()
    for c in connections:
        if c.status == psutil.CONN_ESTABLISHED and c.raddr:
            address = _ip(c.raddr.ip)
            if address:
                peers[address, c.raddr.port] += 1
    return peers


async def _hour(session: AsyncSession) -> dict:
    minute = int(time.time()) // 60 * 60
    result = await session.exec(
        select(ConnectionBucket.node_id, func.sum(ConnectionBucket.attempts), func.sum(ConnectionBucket.errors))
        .where(ConnectionBucket.resolution == 60, col(ConnectionBucket.ts).between(minute - 59 * 60, minute))
        .group_by(ConnectionBucket.node_id)
    )
    return {key: {"attempts": attempts, "errors": errors} for key, attempts, errors in result}


async def _nodes(session: AsyncSession) -> dict:
    # Select only the fields needed for display. Node credentials stay out of the response.
    rows = await session.exec(select(
        Node.id, Node.address, Node.port, Node.protocol, Node.country, Node.exit_ip,
        Node.exit_checked_at, Node.wg_endpoint,
    ))
    nodes = {}
    for key, address, port, protocol, country, exit_ip, checked, wg in rows:
        endpoint = wg if protocol == "wireguard" else None
        if endpoint:
            raw = endpoint.rsplit(":", 1)[-1]
            if raw.isdecimal() and len(raw) <= 5:
                port = int(raw)
        nodes[f"node-{key}"] = {
            "id": key, "host": ds.node_host(address, endpoint), "port": port, "protocol": protocol,
            "country": country, "exit_ip": exit_ip, "exit_checked_at": checked,
        }
    return nodes


async def _match_peers(session: AsyncSession, peers: Counter[Peer], nodes: dict) -> list:
    if not peers:
        return []
    matches: dict[Peer, list] = defaultdict(list)
    ports = {port for _, port in peers}
    hosts = {n["host"] for n in nodes.values() if n["port"] in ports and ds.clean_domain(n["host"])}
    answers = dict((await session.exec(
        select(DomainStat.domain, DomainStat.ips).where(ds.names_in(hosts))
    )).all()) if hosts else {}
    config = await ds.get_config(session)
    for node in nodes.values():
        host, port = node["host"], node["port"]
        if port not in ports:
            continue
        direct = _ip(host)
        try:
            addresses = [direct] if direct else json.loads(answers.get(host, "[]"))
        except ValueError:
            continue
        if not isinstance(addresses, list):
            continue
        for ip in dict.fromkeys(_ip(a) for a in addresses if isinstance(a, str)):
            if ip and (ip, port) in peers:
                matches[ip, port].append({
                    "id": node["id"], "host": host, "source": "ip" if direct else "dns",
                    "hidden": bool(config["exclude_nodes"] or host in config["overrides"]),
                })
    return [
        {"ip": ip, "port": port, "count": n, "matches": matches[ip, port]}
        for (ip, port), n in peers.most_common(100)
    ]


async def traffic_snapshot(session: AsyncSession) -> dict:
    pid = xray_manager.pid
    stats, peers = {}, None
    if pid:
        stats, peers = await asyncio.gather(get_outbound_stats(), asyncio.to_thread(_sockets, pid))
    if pid != xray_manager.pid:
        stats, peers = {}, None
    nodes = await _nodes(session)
    hour = await _hour(session)
    active = (await session.exec(select(Settings.value).where(Settings.key == "active_node_id"))).first()
    routes = []
    for tag, values in stats.items():
        if not (values["uplink"] or values["downlink"]):
            continue
        node = nodes.get(tag)
        routes.append({
            "tag": tag, **values, "node": node,
            "hour": hour.get(node["id"]) if node else None,
        })
    return {
        "at": datetime.now(timezone.utc), "uptime": xray_manager.uptime,
        "active_node_id": int(active) if active and active.isdecimal() else None,
        "routes": routes,
        "peers": await _match_peers(session, peers, nodes) if peers is not None else None,
        "sockets": sum(peers.values()) if peers is not None else None,
        "pairs": len(peers) if peers is not None else None,
    }
