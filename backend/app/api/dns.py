"""DNS management endpoints."""
import asyncio
import logging
import re
import socket
import time
from datetime import datetime, timedelta, timezone
from typing import List, Optional

import httpx
from pydantic import BaseModel, StrictBool
from fastapi import BackgroundTasks, APIRouter, Depends, HTTPException, Query
from sqlmodel import select, func, delete
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.dataplane import dispatch_dataplane
from app.database import get_session
from app.models import DNSRule, DNSQueryLog, Node, NodeCircle, Settings as DBSettings, Subscription
from app.core import dns_policy
from app.core.dns_candidates import plan_for
from app.core.dns_switch import dns_switch
from app.schemas import (
    DNSRuleCreate,
    DNSRuleRead,
    DNSRuleUpdate,
    DNSSettingsRead,
    DNSSettingsUpdate,
    DNSTestNodeRequest,
    DNSTestRequest,
    DNSTestResult,
    DNSQueryLogRead,
    DNSQueryStats,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/dns", tags=["dns"])

_DNS_SETTING_KEYS = {
    "dns_mode",
    "dns_upstream",
    "dns_upstream_secondary",
    "dns_fallback",
    "dns_port",
    "fakedns_enabled",
    "fakedns_pool",
    "fakedns_pool_size",
    "dns_sniffing",
    "bypass_cn_dns",
    "bypass_ru_dns",
    "ru_dns_doh",
    "dns_disable_fallback",
    "dns_query_strategy",
    "host_fallback_dns",
    "dns_outbound",
    "dns_failover_pool",
}


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _get_settings_map(session: AsyncSession) -> dict:
    rows = (await session.exec(select(DBSettings))).all()
    return {r.key: r.value for r in rows}


def _settings_map_to_dns(m: dict) -> DNSSettingsRead:
    return DNSSettingsRead(
        dns_mode=m.get("dns_mode", "plain"),
        dns_upstream=m.get("dns_upstream", "8.8.8.8"),
        dns_upstream_secondary=m.get("dns_upstream_secondary") or None,
        dns_fallback=m.get("dns_fallback") or None,
        dns_port=int(m.get("dns_port", 5353)),
        fakedns_enabled=m.get("fakedns_enabled", "false").lower() == "true",
        fakedns_pool=m.get("fakedns_pool", "198.18.0.0/15"),
        fakedns_pool_size=int(m.get("fakedns_pool_size", 65535)),
        dns_sniffing=m.get("dns_sniffing", "true").lower() == "true",
        bypass_cn_dns=m.get("bypass_cn_dns", "false").lower() == "true",
        bypass_ru_dns=m.get("bypass_ru_dns", "false").lower() == "true",
        ru_dns_doh=m["ru_dns_doh"].lower() == "true" if "ru_dns_doh" in m else None,
        dns_disable_fallback=m.get("dns_disable_fallback", "true").lower() == "true",
        dns_query_strategy=m.get("dns_query_strategy", "UseIPv4"),
        host_fallback_dns=m.get("host_fallback_dns", ""),
        dns_outbound=m.get("dns_outbound", ""),
        dns_failover_pool=m.get("dns_failover_pool", ""),
    )


async def _upsert_setting(session: AsyncSession, key: str, value: str) -> None:
    stmt = select(DBSettings).where(DBSettings.key == key)
    existing = (await session.exec(stmt)).first()
    if existing:
        existing.value = value
    else:
        session.add(DBSettings(key=key, value=value))


async def _auto_reload_xray(
    session: AsyncSession, background_tasks: Optional[BackgroundTasks] = None,
) -> None:
    """Regenerate the xray config and reload if running.

    Called after ANY DNS settings/rule change so the operator sees it
    take effect immediately — same contract the routing-rules endpoints
    have always had. Before this, DNS changes only landed on the next
    xray reload (Start/Restart, NodeCircle rotation, backend restart),
    which made DNS Rules look like they "didn't work" until something
    else happened to reload xray. No-op when xray isn't running — the
    next /system/start builds the fresh config from the saved settings.
    """
    try:
        from app.core.xray import xray_manager
        if not xray_manager.is_running:
            return
        from app.api.system import _regenerate_and_write
        await _regenerate_and_write(session)
        # Deferred when we have a response to protect — the reload
        # restarts xray and would sever the caller's own connection.
        await dispatch_dataplane(background_tasks, "reload", delay=1.5)
    except Exception as exc:
        logger.warning("Auto-reload after DNS change failed: %s", exc)


# ── DNS Settings ──────────────────────────────────────────────────────────────

class HostDohRequest(BaseModel):
    enabled: StrictBool


@router.get("/host-doh")
def host_doh_status():
    from app.core.host_doh import status
    try:
        return status()
    except Exception:
        raise HTTPException(503, "Host DNS status unavailable") from None


@router.put("/host-doh")
def set_host_doh(body: HostDohRequest):
    from app.core.host_doh import apply
    try:
        return apply(body.enabled)
    except Exception as exc:
        logger.warning("Host DoH change failed (%s)", type(exc).__name__)
        raise HTTPException(503, "Could not apply host DoH. Check resolver reachability and host services.") from None

@router.get("/switch")
async def dns_switch_status(session: AsyncSession = Depends(get_session)):
    opts = await _get_settings_map(session)
    pools = []
    for kind, model in (("circle", NodeCircle), ("subscription", Subscription)):
        rows = (await session.exec(select(model.id, model.name).where(model.enabled == True))).all()  # noqa: E712
        pools.extend({"key": f"{kind}-{nid}", "name": name} for nid, name in rows)
    return {**dns_switch.status(), "pools": pools, "pool": dns_policy.pool_key(opts),
            "primary": opts.get("dns_outbound", "")}


async def _validated_dns_outbound(session: AsyncSession, raw: str) -> str:
    """Validate a fixed node here. Pool membership is validated on the merged settings."""
    val = (raw or "").strip()
    if val in ("", "direct") or dns_policy.POOL.fullmatch(val):
        return val
    m = re.fullmatch(r"node-([1-9][0-9]{0,17})", val)
    if not m:
        raise HTTPException(400, 'dns_outbound must be "", "direct" or "node-<id>"')
    node = await session.get(Node, int(m.group(1)))
    if node is None or not node.enabled:
        raise HTTPException(400, "The chosen DNS node does not exist or is disabled")
    from app.core.config_gen import dns_node_dialable
    all_nodes = list((await session.exec(select(Node))).all())
    if not dns_node_dialable(node, all_nodes):
        raise HTTPException(
            400,
            "This node is reached by hostname; DNS through it would loop. "
            "Pick a node whose address is an IP, or use Direct.",
        )
    return val


@router.get("/settings", response_model=DNSSettingsRead)
async def get_dns_settings(session: AsyncSession = Depends(get_session)):
    m = await _get_settings_map(session)
    return _settings_map_to_dns(m)


@router.patch("/settings", response_model=DNSSettingsRead)
async def update_dns_settings(
    body: DNSSettingsUpdate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    updates = body.model_dump(exclude_none=True)
    if "dns_outbound" in updates:
        updates["dns_outbound"] = updates["dns_outbound"].strip()
        if not updates["dns_outbound"].startswith("node-"):
            updates["dns_failover_pool"] = ""
    if updates.keys() & {"dns_mode", "dns_upstream", "dns_upstream_secondary", "dns_fallback",
                          "dns_outbound", "dns_failover_pool"}:
        from app.core.dns_policy import transport, upstreams
        merged = {**(await _get_settings_map(session)), **updates}
        if merged.get("dns_failover_pool") and not merged.get("dns_outbound", "").startswith("node-"):
            raise HTTPException(400, "A backup pool requires a primary node")
        if not merged.get("dns_upstream", "8.8.8.8").strip():
            raise HTTPException(400, "Primary DNS is required")
        if merged.get("dns_mode") == "doh" and any(
            transport(addr) != "doh" for addr in upstreams(merged)
        ):
            raise HTTPException(400, "DoH requires a DNS address or HTTPS URL for every upstream")
        if key := dns_policy.pool_key(merged):
            match = dns_policy.POOL.fullmatch(key)
            if not match:
                raise HTTPException(400, "Invalid DNS source")
            model = NodeCircle if match[1] == "circle" else Subscription
            pool = await session.get(model, int(match[2]))
            if not pool or not pool.enabled:
                raise HTTPException(400, "DNS source unavailable")
            try:
                plan = await plan_for(session, merged)
            except ValueError:
                raise HTTPException(400, "Select DoH with public HTTPS resolvers") from None
            ids = {n.id for n in plan.candidates}
            if plan.primary and plan.primary not in ids:
                raise HTTPException(400, "Primary node is not eligible for automatic DNS")
            if not ids.difference({plan.primary}):
                raise HTTPException(400, "No eligible backup nodes in DNS source")
    if "dns_outbound" in updates:
        # An unchanged value (e.g. a node disabled since it was chosen) must not
        # block saving other DNS settings; only a NEW choice is validated.
        current = (await _get_settings_map(session)).get("dns_outbound", "")
        if (updates["dns_outbound"] or "").strip() != current:
            updates["dns_outbound"] = await _validated_dns_outbound(session, updates["dns_outbound"])
    for field, val in updates.items():
        if field in _DNS_SETTING_KEYS:
            await _upsert_setting(session, field, str(val).lower() if isinstance(val, bool) else str(val))
    await session.commit()

    # Host fallback DNS is the only DNS-page setting that touches the
    # HOST network stack (not the xray config). Apply it additively to
    # the host resolver — non-destructive, keeps DHCP/router DNS first.
    if "host_fallback_dns" in updates:
        try:
            from app.core.network_apply import apply_host_fallback_dns
            raw = str(updates["host_fallback_dns"] or "")
            servers = [s.strip() for s in raw.split(",") if s.strip()]
            apply_host_fallback_dns(servers)
        except Exception as exc:
            logger.warning("host_fallback_dns apply failed: %s", exc)

    # Every other DNS setting (mode, upstreams, queryStrategy, fakedns,
    # bypass toggles, sniffing) lives in the xray config — reload so the
    # change applies now instead of on the next restart.
    xray_keys = set(updates) - {"host_fallback_dns"}
    if xray_keys:
        dns_switch.refresh()
        await _auto_reload_xray(session, background_tasks)

    m = await _get_settings_map(session)
    return _settings_map_to_dns(m)


# ── DNS Rules ─────────────────────────────────────────────────────────────────

@router.get("/rules", response_model=List[DNSRuleRead])
async def list_dns_rules(session: AsyncSession = Depends(get_session)):
    rules = (await session.exec(select(DNSRule).order_by(DNSRule.order))).all()
    return rules


@router.post("/rules", response_model=DNSRuleRead, status_code=201)
async def create_dns_rule(
    body: DNSRuleCreate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    rule = DNSRule(**body.model_dump())
    session.add(rule)
    await session.commit()
    await session.refresh(rule)
    await _auto_reload_xray(session, background_tasks)
    return rule


@router.put("/rules/{rule_id}", response_model=DNSRuleRead)
async def update_dns_rule(
    rule_id: int,
    body: DNSRuleUpdate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    rule = await session.get(DNSRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="DNS rule not found")
    updates = body.model_dump(exclude_none=True)
    for field, val in updates.items():
        setattr(rule, field, val)
    session.add(rule)
    await session.commit()
    await session.refresh(rule)
    await _auto_reload_xray(session, background_tasks)
    return rule


@router.delete("/rules/{rule_id}", status_code=204)
async def delete_dns_rule(
    rule_id: int,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    rule = await session.get(DNSRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="DNS rule not found")
    await session.delete(rule)
    await session.commit()
    await _auto_reload_xray(session, background_tasks)


@router.post("/rules/reorder", status_code=204)
async def reorder_dns_rules(
    ids: List[int],
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    """Reorder DNS rules. Matches the 204 contract of other reorder endpoints
    (routing rules, nodes) — no body on success."""
    for idx, rule_id in enumerate(ids):
        rule = await session.get(DNSRule, rule_id)
        if rule:
            rule.order = idx * 10
            session.add(rule)
    await session.commit()
    await _auto_reload_xray(session, background_tasks)


# ── DNS Query Log ─────────────────────────────────────────────────────────────

@router.get("/queries", response_model=List[DNSQueryLogRead])
async def list_dns_queries(
    domain: Optional[str] = Query(default=None, description="Filter by domain substring"),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    cache_only: bool = Query(default=False),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(DNSQueryLog).order_by(DNSQueryLog.timestamp.desc())
    if domain:
        stmt = stmt.where(DNSQueryLog.domain.contains(domain))
    if cache_only:
        stmt = stmt.where(DNSQueryLog.cache_hit == True)  # noqa: E712
    stmt = stmt.offset(offset).limit(limit)
    rows = (await session.exec(stmt)).all()
    return rows


@router.delete("/queries", status_code=204)
async def clear_dns_queries(session: AsyncSession = Depends(get_session)):
    await session.exec(delete(DNSQueryLog))
    await session.commit()


@router.get("/queries/stats", response_model=DNSQueryStats)
async def dns_query_stats(session: AsyncSession = Depends(get_session)):
    total = (await session.exec(select(func.count()).select_from(DNSQueryLog))).one()
    unique = (await session.exec(
        select(func.count(func.distinct(DNSQueryLog.domain))).select_from(DNSQueryLog)
    )).one()
    cache_hits = (await session.exec(
        select(func.count()).select_from(DNSQueryLog).where(DNSQueryLog.cache_hit == True)  # noqa: E712
    )).one()

    cache_hit_rate = (cache_hits / total) if total > 0 else 0.0

    top_stmt = (
        select(DNSQueryLog.domain, func.count(DNSQueryLog.id).label("count"))
        .group_by(DNSQueryLog.domain)
        .order_by(func.count(DNSQueryLog.id).desc())
        .limit(10)
    )
    top_rows = (await session.exec(top_stmt)).all()
    top_domains = [{"domain": row[0], "count": row[1]} for row in top_rows]

    one_hour_ago = datetime.now(tz=timezone.utc) - timedelta(hours=1)
    queries_last_hour = (await session.exec(
        select(func.count())
        .select_from(DNSQueryLog)
        .where(DNSQueryLog.timestamp >= one_hour_ago)
    )).one()

    return DNSQueryStats(
        total_queries=total,
        unique_domains=unique,
        cache_hit_rate=cache_hit_rate,
        top_domains=top_domains,
        queries_last_hour=queries_last_hour,
    )


# ── DNS Test ──────────────────────────────────────────────────────────────────

async def _resolve_plain(domain: str, server: Optional[str] = None) -> tuple[list[str], int]:
    start = time.monotonic()
    try:
        if server:
            try:
                import dns.resolver  # type: ignore
                resolver = dns.resolver.Resolver(configure=False)
                resolver.nameservers = [server]
                answer = resolver.resolve(domain, "A")
                ips = [str(rdata) for rdata in answer]
                elapsed = int((time.monotonic() - start) * 1000)
                return ips, elapsed
            except ImportError:
                pass

        loop = asyncio.get_event_loop()
        infos = await loop.getaddrinfo(domain, None, type=socket.SOCK_STREAM)
        ips = list({info[4][0] for info in infos})
        elapsed = int((time.monotonic() - start) * 1000)
        return ips, elapsed
    except Exception as exc:
        elapsed = int((time.monotonic() - start) * 1000)
        raise RuntimeError(str(exc)) from exc


def _build_dns_a_query(domain: str, txid: bytes) -> bytes:
    """Build a minimal RFC 1035 DNS query packet for the A record of
    `domain` (one question, RD=1, no EDNS). Shared by the UDP path
    (`_resolve_via_xray`) and the DoH wire-format path (`_resolve_doh`)."""
    header = txid + b'\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00'
    question = b''
    for label in domain.rstrip('.').split('.'):
        lb = label.encode()
        question += bytes([len(lb)]) + lb
    question += b'\x00\x00\x01\x00\x01'  # null root, QTYPE=A, QCLASS=IN
    return header + question


def _parse_dns_a_records(data: bytes, txid: bytes) -> list[str]:
    import struct
    if len(data) < 12 or data[:2] != txid:
        return []
    flags = struct.unpack('>H', data[2:4])[0]
    if not (flags & 0x8000):
        return []
    rcode = flags & 0x000F
    if rcode != 0:
        raise RuntimeError(f'DNS RCODE={rcode}')
    qdcount = struct.unpack('>H', data[4:6])[0]
    ancount = struct.unpack('>H', data[6:8])[0]
    offset = 12
    for _ in range(qdcount):
        while offset < len(data):
            n = data[offset]
            if n & 0xC0 == 0xC0:
                offset += 2
                break
            offset += 1
            if n == 0:
                break
            offset += n
        offset += 4
    ips = []
    for _ in range(ancount):
        if offset >= len(data):
            break
        if data[offset] & 0xC0 == 0xC0:
            offset += 2
        else:
            while offset < len(data):
                n = data[offset]
                offset += 1
                if n == 0:
                    break
                offset += n
        if offset + 10 > len(data):
            break
        rtype, _, _, rdlen = struct.unpack('>HHIH', data[offset:offset + 10])
        offset += 10
        if rtype == 1 and rdlen == 4 and offset + 4 <= len(data):
            ips.append('.'.join(str(b) for b in data[offset:offset + 4]))
        offset += rdlen
    return ips


async def _resolve_via_xray(domain: str) -> tuple[list[str], int]:
    """Send DNS query to xray DNS inbound — all DNS rules apply."""
    import os
    from app.config import settings as app_cfg
    dns_port = app_cfg.dns_port
    start = time.monotonic()

    try:
        import dns.resolver  # type: ignore
        resolver = dns.resolver.Resolver(configure=False)
        resolver.nameservers = ['127.0.0.1']
        resolver.port = dns_port
        resolver.timeout = 5
        resolver.lifetime = 5
        answer = await asyncio.to_thread(resolver.resolve, domain, 'A')
        ips = [str(rdata) for rdata in answer]
        return ips, int((time.monotonic() - start) * 1000)
    except ImportError:
        pass

    txid = os.urandom(2)
    packet = _build_dns_a_query(domain, txid)

    loop = asyncio.get_running_loop()
    future: asyncio.Future[bytes] = loop.create_future()

    class _Proto(asyncio.DatagramProtocol):
        def datagram_received(self, data, addr):
            if not future.done():
                future.set_result(data)
        def error_received(self, exc):
            if not future.done():
                future.set_exception(exc)

    transport, _ = await loop.create_datagram_endpoint(
        _Proto, remote_addr=('127.0.0.1', dns_port)
    )
    try:
        transport.sendto(packet)
        response = await asyncio.wait_for(asyncio.shield(future), timeout=5.0)
    finally:
        transport.close()

    ips = _parse_dns_a_records(response, txid)
    return ips, int((time.monotonic() - start) * 1000)


async def _resolve_doh(domain: str, server: str, proxy: Optional[str] = None) -> tuple[list[str], int]:
    """Resolve an A record over DoH using RFC 8484 wire format
    (`application/dns-message`) — the universal DoH encoding every server
    speaks, including DoH-by-IP (Cloudflare 1.1.1.1, Google 8.8.8.8,
    AdGuard 94.140.14.14, Quad9 9.9.9.9).

    Previously this used the JSON API (`?name=&type=A`,
    `application/dns-json`, the Google/Cloudflare convenience format).
    That is non-standard: AdGuard's `/dns-query` rejects it with HTTP 400,
    so any DNS rule pointing at AdGuard-over-DoH made the diagnostic's
    resolution (and the reachability stage) fail. Wire format works
    everywhere."""
    start = time.monotonic()
    if not server.startswith("http"):
        server = f"https://{server}/dns-query"
    elif not server.endswith("/dns-query") and "/dns-query" not in server:
        server = server.rstrip("/") + "/dns-query"

    # RFC 8484 §4.1: the DNS ID SHOULD be 0 so responses stay HTTP-cache
    # friendly. The server echoes it, and `_parse_dns_a_records` matches
    # the request ID against the response.
    txid = b'\x00\x00'
    query = _build_dns_a_query(domain, txid)

    async with httpx.AsyncClient(timeout=10, proxy=proxy) as client:
        resp = await client.post(
            server,
            content=query,
            headers={
                "Content-Type": "application/dns-message",
                "Accept": "application/dns-message",
            },
        )
        resp.raise_for_status()
        body = resp.content

    ips = _parse_dns_a_records(body, txid)
    elapsed = int((time.monotonic() - start) * 1000)
    return ips, elapsed


@router.post("/trace")
async def dns_trace(body: DNSTestRequest):
    from app.core.dns_trace import domain_name, trace
    try:
        domain = domain_name(body.domain)
    except ValueError:
        raise HTTPException(422, "Enter a domain name") from None
    try:
        hop = dns_switch.current
        result = await asyncio.to_thread(trace, domain)
        if result.get("outbound") == dns_policy.SWITCH_TAG:
            result["outbound"] = dns_switch.tag if hop is dns_switch.current else None
        return result
    except BlockingIOError:
        raise HTTPException(409, "DNS probe already running") from None
    except Exception:
        raise HTTPException(503, "DNS probe failed") from None


@router.post("/test-xray", response_model=DNSTestResult)
async def test_dns_via_xray(body: DNSTestRequest, session: AsyncSession = Depends(get_session)):
    from app.config import settings as app_cfg
    domain = body.domain.strip().rstrip('.')
    server_label = f'xray:{app_cfg.dns_port}'
    try:
        queried_at = datetime.now(timezone.utc)
        ips, latency = await _resolve_via_xray(domain)

        await asyncio.sleep(0.4)

        cutoff = queried_at - timedelta(seconds=1)
        log_entry = (await session.exec(
            select(DNSQueryLog)
            .where(DNSQueryLog.domain == domain)
            .where(DNSQueryLog.timestamp >= cutoff)
            .order_by(DNSQueryLog.id.desc())
            .limit(1)
        )).first()

        if log_entry:
            server_label = log_entry.server_used

        return DNSTestResult(resolved_ips=ips, latency_ms=latency, server_used=server_label)
    except Exception as exc:
        return DNSTestResult(resolved_ips=[], latency_ms=0, server_used=server_label, error=str(exc))


@router.post("/test", response_model=DNSTestResult)
async def test_dns(body: DNSTestRequest):
    domain = body.domain.strip().rstrip(".")
    server = (body.server or "").strip()

    if server:
        from urllib.parse import urlparse
        import ipaddress
        host = urlparse(server).hostname if server.startswith("http") else server
        if host:
            try:
                ip = ipaddress.ip_address(host)
                if ip.is_private or ip.is_loopback or ip.is_link_local:
                    raise HTTPException(400, "DNS server must not be a private address")
            except ValueError:
                pass

    is_doh = server.startswith("https://") or server.startswith("http://")

    try:
        if is_doh:
            ips, latency = await _resolve_doh(domain, server)
            server_used = server
        else:
            ips, latency = await _resolve_plain(domain, server or None)
            server_used = server or "system"

        return DNSTestResult(
            resolved_ips=ips,
            latency_ms=latency,
            server_used=server_used,
        )
    except Exception as exc:
        return DNSTestResult(
            resolved_ips=[],
            latency_ms=0,
            server_used=server or "system",
            error=str(exc),
        )


_TEST_NODE_DEADLINE_S = 25.0


@router.post("/test-node", response_model=DNSTestResult)
async def test_dns_through_node(
    body: DNSTestNodeRequest, session: AsyncSession = Depends(get_session),
):
    """Resolve a domain over DoH THROUGH one node (throwaway tunnel, or the live
    one for the active node) — shows whether DNS works over that path."""
    from urllib.parse import urlparse
    import ipaddress
    from app.core import speedtest as st
    from app.core.healthcheck import HealthChecker

    domain = body.domain.strip().rstrip(".")
    if not domain:
        raise HTTPException(400, "domain is required")
    node = await session.get(Node, body.node_id)
    if node is None:
        raise HTTPException(404, "Node not found")
    if not node.enabled:
        raise HTTPException(400, "Node is disabled")

    def _host_of(srv: str) -> str:
        # "https://h/dns-query", "tls://h", "quic://h:853", "h", "h:53" -> "h"
        if "://" in srv:
            return urlparse(srv).hostname or ""
        return srv.rsplit(":", 1)[0] if srv.count(":") == 1 else srv.strip("[]")

    def _is_private(h: str) -> bool:
        hl = h.lower()
        if hl == "localhost" or hl.endswith((".local", ".internal", ".localhost", ".lan")):
            return True
        try:
            return not ipaddress.ip_address(hl).is_global
        except ValueError:
            return False

    server = (body.server or "").strip()
    if server:
        host = _host_of(server)
        if not host or _is_private(host):
            raise HTTPException(400, "DNS server must not be a private address")
        if not server.startswith("https://"):
            server = host  # DoH is asked of the same host (https://<host>/dns-query)
    else:
        # The saved upstream may be plain/DoT/DoQ or a LAN resolver; this test is
        # DoH through a node, so use its host over DoH, or a public one.
        m = await _get_settings_map(session)
        up = (m.get("dns_upstream") or "").strip()
        host = _host_of(up) if up else ""
        if up.startswith("https://") and host and not _is_private(host):
            server = up
        elif host and not _is_private(host):
            server = host
        else:
            server = "8.8.8.8"
    label = f"{server} via {node.name}"

    proc = None
    tmp_path = None
    try:
        async def _run() -> DNSTestResult:
            nonlocal proc, tmp_path
            if await st._live_socks_ready(node.id):
                port = st.SPEED_PROBE_PORT
            else:
                chain = await st._resolve_chain(node)
                entry_ip = None
                if chain[0].protocol != "naive":
                    entry_ip = await HealthChecker._resolve_direct(chain[0].address)
                elif not chain[0].internal_port or not await st._port_open("127.0.0.1", int(chain[0].internal_port)):
                    return DNSTestResult(resolved_ips=[], latency_ms=0, server_used=label,
                                         error="naive sidecar is not running")
                starting = asyncio.ensure_future(st._start_temp_xray(node, chain, entry_ip))
                try:
                    port, proc, tmp_path, err = await asyncio.shield(starting)
                except asyncio.CancelledError:
                    # Cancelled mid-start: let the start finish, then tear it down
                    # so no xray process / credentials file is left behind.
                    try:
                        _p, _proc, _tmp, _e = await starting
                        await st._cleanup(_proc, _tmp)
                    except Exception:  # noqa: BLE001
                        pass
                    raise
                if proc is None or err:
                    return DNSTestResult(resolved_ips=[], latency_ms=0, server_used=label,
                                         error=err or "could not start a tunnel through the node")
            ips, latency = await _resolve_doh(domain, server, proxy=f"socks5h://127.0.0.1:{port}")
            if not ips:
                return DNSTestResult(resolved_ips=[], latency_ms=latency, server_used=label,
                                     error="DoH answered through the node, but with no address for this domain")
            return DNSTestResult(resolved_ips=ips, latency_ms=latency, server_used=label)

        return await asyncio.wait_for(_run(), timeout=_TEST_NODE_DEADLINE_S)
    except asyncio.TimeoutError:
        return DNSTestResult(resolved_ips=[], latency_ms=0, server_used=label,
                             error="timed out — DoH does not answer through this node")
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return DNSTestResult(resolved_ips=[], latency_ms=0, server_used=label,
                             error=st._why(exc, "dns.test_node"))
    finally:
        await st._cleanup(proc, tmp_path)
