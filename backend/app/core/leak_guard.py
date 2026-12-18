"""LAN-only protection independent of the proxy, router NAT and endpoint lifecycles."""
import asyncio
from collections import Counter
import hashlib
from ipaddress import ip_address
import json
import logging
from pathlib import Path
import re
import subprocess
import time

from pydantic import BaseModel, ConfigDict, StrictBool
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import ipv6, ipv6_probe
from app.core.network_config import host_run
from app.core.wifi import BRIDGE_NAME
from app.database import get_async_engine
from app.models import DNSRule, Settings

log = logging.getLogger(__name__)
KEY = "leak_protection"
TABLE = "pitun_leak"
_KEYS = [KEY, "interface", "operating_mode", "lan_interface", "lan_extra_interfaces", "wan_vlan_id",
         "wan_interface", "dns_mode", "dns_upstream", "dns_upstream_secondary", "dns_fallback",
         "bypass_ru_dns", "bypass_cn_dns", "ru_dns_doh", "dns_outbound", "dns_failover_pool", "dns_disable_fallback"]
# Dedicated public recursive resolver addresses only. Never block a whole CDN.
_DOH4 = ("1.1.1.1", "1.0.0.1", "8.8.8.8", "8.8.4.4")
_DOH6 = ("2606:4700:4700::1111", "2606:4700:4700::1001", "2001:4860:4860::8888", "2001:4860:4860::8844")
_lock = asyncio.Lock()


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: StrictBool
    block_dot: StrictBool
    block_doh: StrictBool


OFF = Policy(enabled=False, block_dot=True, block_doh=False)


def _policy(settings: dict) -> Policy:
    return Policy.model_validate_json(settings[KEY]) if KEY in settings else OFF


def client_port(settings: dict) -> str:
    if settings.get("operating_mode") == "router":
        from app.core.router_mode import _lan_members
        members = _lan_members(settings)
        wan = settings.get("wan_interface", "")
        uplinks = {wan, f"{wan}.{settings.get('wan_vlan_id', '0')}"}
        if not members or not wan or uplinks.intersection(members):
            return ""
        link = BRIDGE_NAME if len(members) > 1 else members[0]
        if link in uplinks:
            return ""
    else:
        link = settings.get("interface", "")
    if link in {"lo", "all", "default"} or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,15}", link):
        return ""
    return link


def _rules(policy: Policy, link: str) -> dict[tuple[str, str], list[str]]:
    """Reserve DNS in a filter hook before the transparent proxy (-151).

    A shared DNAT hook can run after TPROXY even if this nat chain declares a
    lower priority. Mark every client DNS packet with PiTun's TPROXY bypass
    mark before socket selection. A failed redirect still hits dns_miss.
    """
    if not link or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,15}", link):
        raise ValueError("Invalid LAN interface")
    ingress = f'iifname "{link}"'
    both = "meta l4proto { tcp, udp }"
    reject = "reject with icmpx type port-unreachable"
    early = [
        f'{ingress} meta nfproto ipv4 {both} th dport 53 counter meta mark set 255 comment "dns_pre"',
    ]
    if policy.block_dot:
        early.append(f'{ingress} {both} th dport 853 counter {reject} comment "dot"')
    if policy.block_doh:
        for family, addresses in (("ip", _DOH4), ("ip6", _DOH6)):
            destinations = ", ".join(addresses)
            early.append(f'{ingress} {family} daddr {{ {destinations} }} {both} th dport 443 counter {reject} comment "doh"')
    return {
        ("client_dns", "filter hook prerouting priority -165"): early,
        ("dns", "nat hook prerouting priority dstnat - 1"): [
            f'{ingress} meta nfproto ipv4 {both} th dport 53 fib daddr type != local counter redirect to :53 comment "dns"',
        ],
        # A flow established before activation can retain its original NAT
        # binding. On a one-arm gateway Linux may send an ICMP Redirect before
        # the forward hook, so stop these packets immediately after DNAT.
        ("dns_check", "filter hook prerouting priority dstnat + 1"): [
            f'{ingress} meta nfproto ipv4 {both} th dport 53 fib daddr type != local counter drop comment "dns_miss"',
        ],
        ("forwarded", "filter hook forward priority -10"): [
            f'{ingress} meta nfproto ipv6 counter drop comment "ipv6"',
            # Last line of defense if another table changes the destination later.
            f'{ingress} {both} th dport 53 counter drop comment "dns_miss"',
        ],
    }


def render(policy: Policy, link: str) -> str:
    # add/delete/create in one batch. A rejected rule leaves the old table live.
    reset = f"add table inet {TABLE}\ndelete table inet {TABLE}\n"
    if not policy.enabled:
        return reset
    body = []
    for (name, hook), rules in _rules(policy, link).items():
        body.extend([f"chain {name} {{", f"type {hook}; policy accept;", *rules, "}"])
    contents = "\n".join(body)
    version = hashlib.sha256(contents.encode()).hexdigest()[:16]
    return reset + f"table inet {TABLE} {{\nchain policy_{version} {{ }}\n{contents}\n}}\n"


def _nft(*args: str, script: str | None = None) -> str:
    return subprocess.run(["nft", *args], input=script, capture_output=True, text=True,
                          timeout=5, check=True).stdout


def _read_table() -> list:
    try:
        return json.loads(_nft("-j", "list", "table", "inet", TABLE))["nftables"]
    except subprocess.CalledProcessError:
        if f"table inet {TABLE}" not in _nft("list", "tables").splitlines():
            return []
        raise


def _matches(table: list, policy: Policy, link: str) -> bool:
    if not policy.enabled:
        return not table
    if not link:
        return False
    expected = render(policy, link)
    chains = {row["chain"]["name"] for row in table if "chain" in row}
    rules = [row["rule"] for row in table if "rule" in row]
    return (any(name.startswith("policy_") and f"chain {name} " in expected for name in chains)
            and Counter(rule.get("comment") for rule in rules) == Counter(re.findall(r'comment "(\w+)"', expected))
            and all(any("counter" in expr for expr in rule["expr"]) for rule in rules))


def _counts(table: list) -> dict:
    counts = Counter()
    for row in table:
        rule = row.get("rule", {})
        for expr in rule.get("expr", []):
            if "counter" in expr and rule.get("comment") in {"dns", "ipv6", "dns_miss", "dot", "doh"}:
                counts[rule["comment"]] += expr["counter"]["packets"]
    return dict(counts)


def _install(policy: Policy, link: str) -> None:
    script = render(policy, link)
    _nft("-c", "-f", "-", script=script)
    _nft("-f", "-", script=script)


def _ensure(policy: Policy, link: str) -> None:
    if not _matches(_read_table(), policy, link):
        _install(policy, link)


def _resolvers(data: str) -> list:
    result = []
    for line in data.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] == "nameserver":
            try:
                address = ip_address(fields[1].split("%")[0])
            except ValueError:
                continue
            if not address.is_loopback and not address.is_unspecified:
                result.append(str(address))
    return sorted(set(result))


def dns_audit() -> dict:
    # NetworkManager can replace resolv.conf by rename. The old bind mount
    # then points to a different inode. Read the host's current file via nsenter.
    try:
        host = _resolvers(host_run(["cat", "/etc/resolv.conf"], check=True, timeout=2).stdout)
    except (OSError, subprocess.SubprocessError):
        host = None
    try:
        container = _resolvers(Path("/etc/resolv.conf").read_text())
    except OSError:
        container = None
    return {"host": host, "container": container}


class LanMonitor:
    """Remember recent LAN evidence even if one router solicitation goes unanswered."""
    def __init__(self):
        self.link = ""
        self.advertised_dns: dict[str, float] = {}
        self.last = 0.0
        self.risks: dict[str, float] = {}
        self.status = "pending"

    def record(self, sample: dict, now: float) -> None:
        if sample["interface"] != self.link:
            self.risks.clear()
            self.advertised_dns.clear()
        self.link = sample["interface"]
        self.last = now
        self.status = sample["status"]
        for router in sample["routers"]:
            for ip in router["dns"] if isinstance(router["dns"], list) else []:
                self.advertised_dns[ip] = now
            for key in ("dns", "gateway", "dhcpv6", "prefixes"):
                if router[key]:
                    self.risks[key] = now
        self.advertised_dns = {ip: ts for ip, ts in list(self.advertised_dns.items())[-32:] if now - ts < 600}

    def recent(self, link: str, now: float) -> list[str]:
        if link != self.link:
            return []
        return sorted(k for k, seen in self.risks.items() if now - seen < 600)


_monitor = LanMonitor()


async def _settings(session: AsyncSession) -> dict:
    rows = (await session.exec(select(Settings).where(col(Settings.key).in_(_KEYS)))).all()
    return {row.key: row.value for row in rows}


async def save(session: AsyncSession, policy: Policy) -> None:
    """Commit only after the kernel accepts the batch. Restore on DB failure."""
    async with _lock:
        settings = await _settings(session)
        old = _policy(settings)
        link = client_port(settings)
        if policy.enabled and (not link or link not in ipv6.flags()):
            raise ValueError("LAN unavailable")
        row = (await session.exec(select(Settings).where(Settings.key == KEY))).first()
        if row is None:
            row = Settings(key=KEY, value=policy.model_dump_json())
        else:
            row.value = policy.model_dump_json()
        session.add(row)
        await session.flush()
        try:
            await asyncio.to_thread(_ensure, policy, link)
        except Exception:
            await session.rollback()
            raise
        try:
            await session.commit()
        except Exception:
            await session.rollback()
            await asyncio.to_thread(_install, old, link)
            raise
        if not policy.enabled:
            _monitor.risks.clear()
            _monitor.advertised_dns.clear()
        _monitor.last = 0


def _dns_paths(settings: dict, rules: list[DNSRule]) -> list[dict]:
    from app.core.config_gen import _build_dns_section
    from app.core.dns_policy import local_resolver, resolver_host, transport, upstreams, pool_key
    from app.core.dns_switch import dns_switch
    route = (dns_switch.tag or "—") if pool_key(settings) else settings.get("dns_outbound", "")
    defaults = upstreams(settings)
    servers = _build_dns_section(settings, rules)["servers"]
    paths = []
    for server in servers:
        if not isinstance(server, dict) or server["address"] == "fakedns":
            continue
        addr = server["address"]
        scoped = bool(server.get("domains"))
        paths.append({
            "role": server["tag"] if scoped else defaults.get(addr, "dns_upstream"),
            "host": resolver_host(addr), "transport": transport(addr),
            "local": local_resolver(addr),
            "outbound": "direct" if scoped else route,
        })
    return paths


def _has_plain_dns(settings: dict, rules: list[DNSRule]) -> bool:
    return any(p["transport"] in ("tcp", "plain") for p in _dns_paths(settings, rules))


def _snapshot(settings: dict, rules: list[DNSRule]) -> dict:
    policy = _policy(settings)
    link = client_port(settings)
    flags = ipv6.flags()
    try:
        table = _read_table()
        applied = _matches(table, policy, link)
        counts = _counts(table)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        applied, counts = None, {}
    paths = _dns_paths(settings, rules)
    return {
        "policy": policy, "interface": link, "available": bool(link and link in flags),
        "applied": applied, "counts": counts, "ipv6_disabled": ipv6.effective(flags),
        "resolvers": dns_audit(), "dns_mode": settings.get("dns_mode", "plain"),
        "plain_exceptions": any(p["transport"] in ("plain", "tcp") for p in paths),
        "dns_paths": paths,
        "advertised_dns": [ip for ip, seen in _monitor.advertised_dns.items()
                           if time.monotonic() - seen < 600] if policy.enabled and link == _monitor.link else [],
        "risks": _monitor.recent(link, time.monotonic()) if policy.enabled else [],
        "monitor": _monitor.status if _monitor.link == link and policy.enabled and _monitor.last else "pending",
    }


async def report(session: AsyncSession) -> dict:
    async with _lock:
        settings = await _settings(session)
        rules = (await session.exec(select(DNSRule).where(col(DNSRule.enabled).is_(True)))).all()
    return await asyncio.to_thread(_snapshot, settings, list(rules))


async def reconcile(*, probe: bool = True) -> None:
    """Refresh after boot, interface changes, and external firewall reloads."""
    async with _lock:
        async with AsyncSession(get_async_engine()) as session:
            settings = await _settings(session)
        policy = _policy(settings)
        link = client_port(settings)
        # If a LAN becomes a WAN, never leave the old interface protected.
        await asyncio.to_thread(_ensure, policy if link else OFF, link)
    # Firewall rules apply immediately, even while the LAN is being built.
    if not probe or ipv6.network_lock.locked():
        return
    now = time.monotonic()
    if not policy.enabled or not link or (_monitor.link == link and _monitor.last and now - _monitor.last < 120):
        return
    before = _monitor.recent(link, now)
    async with ipv6.network_lock:
        sample = await asyncio.to_thread(ipv6_probe._lan, link)
    _monitor.record(sample, now)
    if set(_monitor.recent(link, now)) - set(before):
        from app.core.events import record_event
        await record_event(category="network.ipv6_advertisement", severity="warning",
                           title="IPv6 router or DNS announced on the client LAN", dedup_window_sec=600)


async def watch(boot: asyncio.Task | None = None) -> None:
    while True:
        try:
            await reconcile(probe=boot is None or boot.done())
        except Exception as exc:
            log.warning("LAN leak protection reconciliation failed (%s)", type(exc).__name__)
        await asyncio.sleep(15)
