"""Preview and confirm a router LAN change without rebuilding WAN or the AP."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
import json
import logging
from pathlib import Path
import time
import uuid

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from fastapi import HTTPException
from sqlmodel import select

from app.core import dhcp, ipv6, lan_host as host, network_config as nc, network_setup, router_mode
from app.models import Device, Settings

log = logging.getLogger(__name__)
PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
MARKER = "lan_last_confirmed_trial"
lock = asyncio.Lock()


class LanError(ValueError):
    """Stable reason codes translated by the router page."""


async def guard():
    """Serialize competing changes with the staging and confirmation steps."""
    async with lock:
        if host.PENDING.exists():
            raise HTTPException(409, "A LAN change is awaiting confirmation.")
        yield


def pending() -> dict | None:
    state = host.read()
    if not state:
        return None
    return {
        "id": state["id"], "old": state["old"], "new": state["new"],
        "waiting": state["phase"] == "waiting",
        "seconds_left": max(0, int(state["expires"] - time.monotonic())),
    }


def _network(address: str) -> IPv4Interface:
    try:
        lan = IPv4Interface(address)
    except ValueError as exc:
        raise LanError("invalid_address") from exc
    if (str(lan) != address or lan.network.prefixlen > 30
            or lan.ip in (lan.network.network_address, lan.network.broadcast_address)
            or not any(lan.network.subnet_of(net) for net in PRIVATE)):
        raise LanError("invalid_address")
    return lan


def _pool(m: dict, old: IPv4Interface, new: IPv4Interface) -> tuple[str, str]:
    # Preserve familiar host numbers where possible, including custom pools.
    if m.get("dhcp_pool_start") and m.get("dhcp_pool_end"):
        start, end = (int(IPv4Address(m[k])) - int(old.network.network_address)
                      for k in ("dhcp_pool_start", "dhcp_pool_end"))
        if 0 < start <= end < new.network.num_addresses - 1 and not (
                new.network[start] <= new.ip <= new.network[end]):
            return str(new.network[start]), str(new.network[end])
    try:
        return dhcp.default_pool_for(str(new.network), str(new.ip))
    except dhcp.DhcpConfigError as exc:
        raise LanError("small_network") from exc


@dataclass
class Source:
    old: IPv4Interface
    link: str
    profile: str
    networks: list[dict]
    panel_ips: list[str] | None


def inspect(m: dict) -> Source:
    if m.get("operating_mode") != "router":
        raise LanError("router_only")
    if m.get("router_mode_confirm_deadline") or host.PENDING.exists():
        raise LanError("pending")
    members = router_mode._lan_members(m)
    wan = m.get("wan_interface")
    default, _ = nc.read_default_route()
    if not members or not wan or not default or wan in members or default in members:
        raise LanError("unsafe_link")
    bridged = len(members) > 1 or (m.get("wifi_band") == "dual" and m.get("wifi_enabled") == "true")
    link = router_mode.wifi_mod.BRIDGE_NAME if bridged else members[0]
    ports = {p["name"]: p for p in nc.list_interfaces()}
    if (link in (default, wan) or wan not in ports or any(p not in ports for p in members)
            or any((ports[p].get("master") or "") != (link if bridged else "") for p in members)):
        raise LanError("unsafe_link")
    info = network_setup.setup_inventory()
    if info is None:
        raise LanError("scan_failed")
    networks = info["networks"]
    addresses = [n for n in networks if n["device"] in (*members, link) and n["source"] == "address"]
    if len(addresses) != 1 or addresses[0]["device"] != link:
        raise LanError("unsafe_link")
    old = _network(addresses[0]["cidr"])
    profiles = [p for p in nc.ethernet_profiles() or []
                if p.get("connection.interface-name") in members and p.get("connection.autoconnect") == "yes"]
    if len(profiles) != 1:
        raise LanError("profile")
    profile = profiles[0]
    if (profile.get("ipv4.method") != "manual" or profile.get("ipv4.gateway")
            or profile.get("ipv4.addresses") != str(old)):
        raise LanError("profile")
    if not all(nc.host_path_exists(p) for p in ("/run/systemd/system", "/usr/bin/systemd-run", "/usr/bin/python3")):
        raise LanError("watchdog")
    return Source(old, link, str(uuid.UUID(profile["uuid"])), networks, info["panel_ips"])


def plan(m: dict, source: Source, address: str, leases: list[dhcp.StaticLease]) -> dict:
    old, new = source.old, _network(address)
    if new == old:
        raise LanError("unchanged")
    for row in source.networks:
        net = IPv4Interface(row["cidr"]).network
        if row["source"] == "saved" and row["device"] in router_mode._lan_members(m) and row["cidr"] == str(old):
            continue
        if row["device"] == source.link and net == old.network:
            continue
        if net.overlaps(new.network):
            raise LanError("overlap", row["cidr"], row["device"])
    if m.get("wan_mode") == "static" and m.get("wan_static_address"):
        if IPv4Interface(m["wan_static_address"]).network.overlaps(new.network):
            raise LanError("overlap", m["wan_static_address"], "WAN")
    for lease in leases:
        reserved = IPv4Address(lease.ip)
        if reserved not in new.network or reserved in (new.ip, new.network.network_address, new.network.broadcast_address):
            raise LanError("reservation", lease.ip)
    enabled = (m.get("dhcp_enabled") or "true").lower() == "true"
    start, end = "", ""
    if enabled or (m.get("dhcp_pool_start") and m.get("dhcp_pool_end")):
        try:
            start, end = _pool(m, old, new)
        except LanError:
            if enabled:
                raise
    conf = ""
    if enabled:
        conf = dhcp.render_dnsmasq_conf(dhcp.DhcpConfig(
            source.link, str(new.network), str(new.ip), start, end,
            int(m.get("dhcp_lease_hours") or 12), static_leases=leases,
        ))
    result = {
        "old": str(old), "new": str(new), "link": source.link,
        "dhcp": enabled, "pool_start": start, "pool_end": end,
        "old_start": m.get("dhcp_pool_start", ""), "old_end": m.get("dhcp_pool_end", ""),
        "network": str(new.network), "certificate": str(new.ip) not in (source.panel_ips or []),
    }
    stamp = [result, source.profile, source.networks, source.panel_ips, conf, m.get("wan_interface"),
             m.get("lan_interface"), m.get("lan_extra_interfaces"), m.get("wan_mode"),
             m.get("wan_static_address"), m.get("wifi_enabled")]
    result["revision"] = hashlib.sha256(json.dumps(stamp, sort_keys=True).encode()).hexdigest()
    return {**result, "conf": conf}


def _check_neighbors(link: str, address: str) -> None:
    """Block known peers, including clients without a DHCP reservation."""
    try:
        peers = network_setup._ip_rows("neigh", "show", "dev", link)
    except (OSError, ValueError, TimeoutError) as exc:
        raise LanError("scan_failed") from exc
    ip = str(IPv4Interface(address).ip)
    if any(p.get("dst") == ip and p.get("lladdr") for p in peers):
        raise LanError("occupied", ip, link)


def _leaf(old: str, new: str) -> bytes:
    """Sign only a new public leaf, retaining the panel key, trusted CA and management SANs."""
    folder = host.CERT.parent
    leaf = x509.load_pem_x509_certificate(host.CERT.read_bytes())
    ca = x509.load_pem_x509_certificate((folder / "pitun-ca.crt").read_bytes())
    ca_key = serialization.load_pem_private_key((folder / "pitun-ca.key").read_bytes(), password=None)
    panel = serialization.load_pem_private_key((folder / "pitun.key").read_bytes(), password=None)
    if ca_key.public_key() != ca.public_key() or panel.public_key() != leaf.public_key():
        raise LanError("certificate")
    leaf.verify_directly_issued_by(ca)
    names = list(leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value)
    old_ip = x509.IPAddress(IPv4Interface(old).ip)
    new_ip = x509.IPAddress(IPv4Interface(new).ip)
    names = [name for name in names if name not in (old_ip, new_ip)] + [new_ip]
    now = datetime.now(timezone.utc)
    expires = min(ca.not_valid_after_utc, now + timedelta(days=3650))
    if expires <= now or ca.not_valid_before_utc > now:
        raise LanError("certificate")
    builder = (x509.CertificateBuilder().subject_name(leaf.subject).issuer_name(ca.subject)
               .public_key(leaf.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now - timedelta(minutes=5)).not_valid_after(expires))
    for ext in leaf.extensions:
        value = x509.SubjectAlternativeName(names) if isinstance(ext.value, x509.SubjectAlternativeName) else ext.value
        builder = builder.add_extension(value, ext.critical)
    cert = builder.sign(ca_key, hashes.SHA256())
    cert.verify_directly_issued_by(ca)
    return cert.public_bytes(serialization.Encoding.PEM)


def _host(action: str, trial: str) -> None:
    result = nc.host_run(["python3", "-I", str(host.DIR / "host.py"), action, trial], timeout=65)
    if result.returncode:
        log.error("LAN helper %s failed (exit %s)", action, result.returncode)
        raise LanError("operation_failed")


def _stage(data: dict, profile: str) -> dict:
    try:
        pem = _leaf(data["old"], data["new"])
    except Exception as exc:
        raise LanError("certificate") from exc
    host.DIR.mkdir(mode=0o700, exist_ok=True)
    host.atomic(host.DIR / "host.py", Path(host.__file__).read_bytes())
    host.atomic(host.DIR / "old.crt", host.CERT.read_bytes())
    host.atomic(host.DIR / "new.crt", pem)
    if data["dhcp"]:
        host.atomic(host.DIR / "old.conf", host.DNS.read_bytes())
        host.atomic(host.DIR / "new.conf", data["conf"].encode())
    state = {k: v for k, v in data.items() if k != "conf"}
    state.update(id=uuid.uuid4().hex, profile=profile, expires=time.monotonic() + host.WINDOW)
    host.save(state, "staged")
    _host("apply", state["id"])
    trial = pending()
    if not trial or not trial["waiting"]:
        raise LanError("operation_failed")
    return trial


async def preview(session, address: str | None = None, revision: str | None = None) -> dict:
    async with lock, ipv6.network_lock:
        m = await router_mode._settings_map(session)
        source = await asyncio.to_thread(inspect, m)
        if address is None:
            return {"address": str(source.old), "link": source.link,
                    "covered": str(source.old.ip) in (source.panel_ips or [])}
        devices = (await session.exec(select(Device).where(Device.dhcp_reserved_ip != None))).all()  # noqa: E711
        leases = [dhcp.StaticLease(d.mac, d.dhcp_reserved_ip, router_mode._safe_lease_name(d.name or d.hostname or ""))
                  for d in devices if d.mac and d.dhcp_reserved_ip]
        data = plan(m, source, address, leases)
        await asyncio.to_thread(_check_neighbors, source.link, address)
        if revision is None:
            return {k: v for k, v in data.items() if k != "conf"}
        if revision != data["revision"]:
            raise LanError("stale")
        if data["dhcp"] and not (await dhcp.status())["running"]:
            raise LanError("dhcp_unavailable")
        return await asyncio.to_thread(_stage, data, source.profile)


async def _recover(session, state: dict) -> None:
    m = await router_mode._settings_map(session)
    action = "finish" if m.get(MARKER) == state["id"] else "rollback"
    await asyncio.to_thread(_host, action, state["id"])


async def recover(session, *, boot: bool = False) -> bool:
    if not host.PENDING.exists():
        return False
    async with lock, ipv6.network_lock:
        state = host.read()
        if not state:
            return False
        if boot or state["phase"] != "waiting" or state["expires"] <= time.monotonic():
            await _recover(session, state)
        return True


async def resolve(session, trial: str, *, keep: bool) -> None:
    async with lock, ipv6.network_lock:
        state = host.read()
        if not state or state["id"] != trial or state["phase"] != "waiting":
            raise LanError("expired")
        if not keep or state["expires"] <= time.monotonic():
            await _recover(session, state)
            if keep:
                raise LanError("expired")
            return
        try:
            await asyncio.to_thread(_host, "commit", trial)
            changes = {
                MARKER: trial, "lan_cidr": state["network"],
                "gateway_ip": str(IPv4Interface(state["new"]).ip),
                "dhcp_pool_start": state["pool_start"], "dhcp_pool_end": state["pool_end"],
            }
            rows = (await session.exec(select(Settings).where(Settings.key.in_(list(changes))))).all()
            for row in rows:
                row.value = changes.pop(row.key)
                session.add(row)
            for key, value in changes.items():
                session.add(Settings(key=key, value=value))
            await session.commit()
        except Exception:
            await session.rollback()
            await _recover(session, state)
            raise
        await asyncio.to_thread(_host, "finish", trial)
