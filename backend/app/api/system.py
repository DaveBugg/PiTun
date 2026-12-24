"""System control: start/stop/status/mode/settings."""
import asyncio
import hashlib
import json
import logging
import subprocess
from ipaddress import IPv4Interface
from typing import List, Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import ipv6, lan_change
from app.core.dataplane import dispatch_dataplane
from app.core.mac_routing import MacRouting
from app.core.network_config import read_interface_address
from app.database import get_async_engine, get_session
from app.models import BalancerGroup, Device, DNSRule, Node, RoutingRule, RoutingSet, Settings as DBSettings
from app.core.device_scanner import get_device_macs_for_mode
from app.schemas import (
    ActiveNodeUpdate,
    DataVersions,
    GatewayLanUpdate,
    HostVersions,
    HttpsCertReissueResult,
    ModeUpdate,
    PitunVersions,
    RuntimeVersions,
    SettingsRead,
    SettingsUpdate,
    SystemStatus,
    SystemVersions,
    ThirdPartyVersions,
    UpdateCheckResult,
    UpdateStartRequest,
    UpdateStatus,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/system", tags=["system"])


def _safe_int(settings_map: dict, key: str, default: int) -> int:
    """Read an integer setting with a hardened fallback.

    DB Settings are stored as strings and can be corrupted (manual edit,
    bad migration, UI glitch) — a single bad value previously crashed
    `/start` with a bare `ValueError` from `int("abc")` and left the user
    unable to bring up the proxy. This helper returns `default` on any
    parse failure instead.
    """
    try:
        raw = settings_map.get(key)
        if raw is None or raw == "":
            return default
        return int(raw)
    except (TypeError, ValueError):
        import logging
        logging.getLogger(__name__).warning(
            "Invalid int value for setting %r: %r — falling back to %d",
            key, settings_map.get(key), default,
        )
        return default


def _detect_ip(interface: str) -> str:
    """Detect the usable IPv4 address shown in the interface inventory."""
    address, _ = read_interface_address(interface)
    return address or ""


def _detect_cidr(interface: str) -> str:
    """Derive a fallback LAN subnet from the live IPv4 address and prefix."""
    address, prefix = read_interface_address(interface)
    if not address or prefix is None:
        return ""
    try:
        return str(IPv4Interface(f"{address}/{prefix}").network)
    except ValueError:
        return ""


_HOST_RESOLV = "/host/resolv.conf"  # bind-mounted from host /etc/resolv.conf


async def apply_system_toggles_on_boot() -> None:
    """Apply disable_ipv6 and dns_over_tcp from DB to host on startup.

    /proc/sys values reset after reboot, so we re-apply saved state.
    resolv.conf survives reboot, but we ensure consistency anyway.
    """
    import logging
    _log = logging.getLogger(__name__)

    try:
        from sqlmodel import select
        from sqlmodel.ext.asyncio.session import AsyncSession
        from app.database import get_async_engine
        from app.models import Settings as DBSettings

        async with AsyncSession(get_async_engine()) as session:
            rows = (await session.exec(select(DBSettings))).all()
            m = {r.key: r.value for r in rows}

        if not await ipv6.apply_async(m):
            _log.warning("Check host IPv6 policy in Diagnostics")

        # DNS over TCP
        dns_over_tcp = m.get("dns_over_tcp", "false").lower() == "true"
        try:
            with open(_HOST_RESOLV) as f:
                lines = [l for l in f.read().splitlines() if "use-vc" not in l]
            if dns_over_tcp:
                lines.append("options use-vc")
            with open(_HOST_RESOLV, "w") as f:
                f.write("\n".join(lines) + "\n")
            _log.info("Applied dns_over_tcp=%s on boot", dns_over_tcp)
        except Exception:
            pass

        # Host fallback DNS — additive resolvers for the box's own
        # resolution. Idempotent, so re-applying on every boot is safe
        # and self-heals if NetworkManager/DHCP dropped our entries.
        host_fallback = m.get("host_fallback_dns", "").strip()
        if host_fallback:
            try:
                from app.core.network_apply import apply_host_fallback_dns
                servers = [s.strip() for s in host_fallback.split(",") if s.strip()]
                res = apply_host_fallback_dns(servers)
                _log.info("Applied host_fallback_dns on boot: %s", res.get("detail"))
            except Exception as exc:
                _log.warning("host_fallback_dns boot apply failed: %s", exc)

    except Exception as exc:
        _log.warning("Failed to apply system toggles on boot: %s", exc)


def _detect_resolv_use_vc(fallback: bool) -> bool:
    """Check if host /etc/resolv.conf contains 'options use-vc'."""
    try:
        with open(_HOST_RESOLV) as f:
            return "use-vc" in f.read()
    except Exception:
        return fallback


# ── Helper ────────────────────────────────────────────────────────────────────

async def _get_setting(session: AsyncSession, key: str) -> Optional[str]:
    row = (await session.exec(select(DBSettings).where(DBSettings.key == key))).first()
    return row.value if row else None


async def _set_setting(session: AsyncSession, key: str, value: str) -> None:
    row = (await session.exec(select(DBSettings).where(DBSettings.key == key))).first()
    if row:
        row.value = value
        session.add(row)
    else:
        session.add(DBSettings(key=key, value=value))


async def _collect_vpn_server_ips(session: AsyncSession) -> List[str]:
    nodes = (await session.exec(select(Node).where(Node.enabled == True))).all()
    return list({n.address for n in nodes if n.address})


# ── Status ────────────────────────────────────────────────────────────────────

@router.get("/status", response_model=SystemStatus)
async def get_status(session: AsyncSession = Depends(get_session)):
    from app.core.xray import xray_manager
    from app.core.nftables import nftables_manager

    mode = await _get_setting(session, "mode") or "rules"
    active_id_str = await _get_setting(session, "active_node_id") or ""
    active_node = None
    active_node_id = None
    if active_id_str:
        try:
            active_node_id = int(active_id_str)
            active_node = await session.get(Node, active_node_id)
        except ValueError:
            pass

    version = xray_manager.version or await xray_manager.get_version()
    nft_active = await nftables_manager.is_active()

    # Last xray config validation error (written by config_gen.write_config
    # since v1.2.5). None / empty means the most recent validation passed
    # — frontend hides the banner.
    last_validation_error = await _get_setting(session, "last_xray_validation_error")

    from app.config import APP_VERSION
    return SystemStatus(
        running=xray_manager.is_running,
        pid=xray_manager.pid,
        uptime_seconds=xray_manager.uptime,
        mode=mode,
        active_node_id=active_node_id,
        active_node_name=active_node.name if active_node else None,
        nftables_active=nft_active,
        version=version,
        app_version=APP_VERSION,
        last_xray_validation_error=last_validation_error or None,
    )


# ── Full version snapshot ─────────────────────────────────────────────────────

@router.get("/versions", response_model=SystemVersions)
async def get_versions():
    """Gather a complete version dump for the sidebar popover / About tab.

    Each sub-section is defensive: a missing /etc/os-release or broken
    docker socket degrades to `None`, the rest of the response still
    renders. PiTun-owned versions come from `app.config.APP_VERSION`
    (single source of truth — bump once, read everywhere).
    """
    import logging
    import os
    from datetime import datetime, timezone
    import platform

    from app.config import APP_VERSION, settings
    from app.core.xray import xray_manager

    log = logging.getLogger(__name__)

    pitun = PitunVersions(backend=APP_VERSION, naive_image=APP_VERSION)

    # Runtime: xray binary, python interpreter.
    xray_ver = xray_manager.version or await xray_manager.get_version()
    runtime = RuntimeVersions(xray=xray_ver, python=platform.python_version())

    # Host: `pid: host` in compose means `os.uname()` already returns the
    # host kernel — no bind-mount needed for that. For the distro name we
    # look at `/host/os-release` (bind-mounted in compose); fall back to
    # `/etc/os-release` which — inside the backend image — is Debian
    # (python:3.11-slim), NOT the real host, so we flag it as such to
    # avoid confusing the user.
    host = HostVersions()
    try:
        uname = os.uname()
        host.kernel = uname.release
        host.arch = uname.machine
    except Exception as exc:
        log.debug("versions: uname failed: %s", exc)

    host_release_candidates = ["/host/os-release", "/host/etc/os-release"]
    os_release_src = next((p for p in host_release_candidates if os.path.exists(p)), None)
    if os_release_src:
        try:
            host.os = _parse_os_release(os_release_src)
        except Exception as exc:
            log.debug("versions: parsing %s failed: %s", os_release_src, exc)
    else:
        # Fall back to container's own /etc/os-release, but mark it so the
        # UI knows this is NOT the host distro. Better than showing nothing.
        try:
            distro = _parse_os_release("/etc/os-release")
            host.os = f"{distro} (container)" if distro else None
        except Exception as exc:
            log.debug("versions: /etc/os-release parse failed: %s", exc)

    # Docker engine version + the nginx container image tag (the nginx
    # running as reverse proxy is `pitun-nginx`). We skip `pitun-frontend`
    # entirely — it IS built on nginx:alpine but the user-facing "nginx
    # version" should reflect the actual ingress proxy. `pitun-docker-proxy`
    # only exists with COMPOSE_PROFILES=secure.
    third_party = ThirdPartyVersions()
    try:
        from app.core.naive_manager import naive_manager
        client = naive_manager._get_client()
        host.docker = client.version().get("Version")
        for ctr_name, attr in (("pitun-nginx", "nginx"), ("pitun-docker-proxy", "socket_proxy")):
            try:
                c = client.containers.get(ctr_name)
                tag = c.image.tags[0] if c.image.tags else c.image.id[:12]
                setattr(third_party, attr, _short_tag(tag))
            except Exception:
                continue
    except Exception as exc:
        log.debug("versions: docker client introspection failed: %s", exc)

    # Data: migration HEAD from alembic_version table + geo-data mtimes
    # so the user can tell how stale the xray rules are without opening
    # the GeoData page.
    data_block = DataVersions()
    try:
        from sqlmodel.ext.asyncio.session import AsyncSession
        from sqlalchemy import text as sql_text
        from app.database import get_async_engine
        async with AsyncSession(get_async_engine()) as session:
            result = await session.execute(sql_text("SELECT version_num FROM alembic_version"))
            row = result.first()
            if row:
                data_block.alembic_rev = row[0]
    except Exception as exc:
        log.debug("versions: alembic_version query failed: %s", exc)

    for attr, path in (
        ("geoip_mtime", settings.xray_geoip_path),
        ("geosite_mtime", settings.xray_geosite_path),
    ):
        try:
            if os.path.exists(path):
                ts = os.stat(path).st_mtime
                iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
                setattr(data_block, attr, iso)
        except Exception as exc:
            log.debug("versions: stat %s failed: %s", path, exc)

    return SystemVersions(
        pitun=pitun,
        runtime=runtime,
        third_party=third_party,
        host=host,
        data=data_block,
    )


def _parse_os_release(path: str) -> str | None:
    """Extract PRETTY_NAME from /etc/os-release-style files."""
    with open(path, "r") as f:
        entries = dict(
            line.strip().split("=", 1)
            for line in f
            if "=" in line and not line.startswith("#")
        )
    return entries.get("PRETTY_NAME", "").strip('"') or None


def _short_tag(tag: str) -> str:
    """Strip registry prefix from a docker image tag for display."""
    if ":" in tag:
        return tag.rsplit("/", 1)[-1]
    return tag


# ── Start / Stop / Restart ────────────────────────────────────────────────────

async def _apply_nftables(session: AsyncSession, settings_map: dict) -> str:
    """Apply nftables rules with device filtering. Returns inbound_mode."""
    from app.core.nftables import nftables_manager, RoutingSetSpec
    from app.core.config_gen import collect_routing_set_context

    mode = settings_map.get("mode", "rules")
    inbound_mode = settings_map.get("inbound_mode", "tproxy")

    # Bypass mode: no tproxy needed — flush nftables and let traffic go direct
    if mode == "bypass":
        await nftables_manager.flush()
        return inbound_mode

    rules = list((await session.exec(select(RoutingRule).where(RoutingRule.enabled == True))).all())
    routing_sets, device_set_macs = await collect_routing_set_context(session)
    mac_routes = await MacRouting.load(session, rules, device_set_macs, settings_map)
    bypass_macs = list(mac_routes.bypass)
    bypass_dsts = _collect_bypass_dsts(rules)

    # Auto-bypass all enabled naive upstream server IPs. The sidecar runs in
    # host netns and opens a plain TCP socket to its upstream — without this
    # the output mangle hook would mark that packet for tproxy and loop it
    # back through xray → the naive sidecar → forever. Xray's own outbounds
    # set SO_MARK=255 to break the loop; naive can't, so we bypass by dest.
    naive_dsts = await _collect_naive_bypass_dsts(session)
    if naive_dsts:
        bypass_dsts = list(bypass_dsts) + naive_dsts

    # Optional: x-ui panel hosts (Settings → `xui_panel_bypass`, off by default).
    panel_dsts = await _collect_panel_bypass_dsts(session, settings_map)
    if panel_dsts:
        bypass_dsts = list(bypass_dsts) + panel_dsts

    device_info = await get_device_macs_for_mode(session)
    device_mode = device_info["mode"]

    if device_mode == "exclude_list":
        bypass_macs.extend(device_info["exclude_macs"])

    # Per-RoutingSet nftables plumbing (v1.4). Build one RoutingSetSpec
    # per non-empty set so nftables can render its MAC set + per-set
    # TPROXY redirect. Empty sets are skipped — they generate no
    # plumbing and config_gen also omits their xray inbound, so the
    # rendering stays in sync between the two layers.
    routing_set_specs: list[RoutingSetSpec] = []
    if mode == "rules" and inbound_mode in ("tproxy", "both"):
        for path in mac_routes.paths:
            routing_set_specs.append(RoutingSetSpec(
                set_id=path.port, macs=tuple(path.macs), tproxy_port=path.port, mac_rule=True,
            ))
    for rs in routing_sets:
        if rs.id is None:
            continue
        macs = device_set_macs.get(rs.id) or []
        if not macs:
            continue
        routing_set_specs.append(RoutingSetSpec(
            set_id=rs.id,
            macs=tuple(macs),
            tproxy_port=rs.tproxy_port,
        ))

    applied = await nftables_manager.apply_rules(
        inbound_mode=inbound_mode,
        bypass_macs=bypass_macs,
        bypass_dst_cidrs=bypass_dsts,
        include_macs=device_info["include_macs"] if device_mode == "include_only" else None,
        device_routing_mode=device_mode,
        tproxy_tcp=_safe_int(settings_map, "tproxy_port_tcp", 7893),
        tproxy_udp=_safe_int(settings_map, "tproxy_port_udp", 7894),
        dns_port=_safe_int(settings_map, "dns_port", 5353),
        block_quic=settings_map.get("block_quic", "true").lower() == "true",
        kill_switch=settings_map.get("kill_switch", "false").lower() == "true",
        routing_set_specs=routing_set_specs,
    )
    if applied is False:
        raise RuntimeError("Could not apply traffic rules")
    return inbound_mode


@router.post("/start", status_code=204)
async def start_proxy(
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    await _regenerate_and_write(session)
    settings_map = await _load_settings_map(session)

    # xray FIRST, nftables SECOND (same order as the routing-set path).
    # Applying nftables first meant a failed start — busy lock, missing
    # binary, bad config — left the whole LAN redirected into a TPROXY
    # port nobody was listening on: total loss of internet from a state
    # that was working a second earlier.
    #
    # Both run AFTER the response: starting xray drops every connection
    # it carries, including the browser that issued this request when the
    # UI is reached through the box. See core/dataplane.py.
    await dispatch_dataplane(background_tasks, "start")

    inbound_mode = settings_map.get("inbound_mode", "tproxy")

    if inbound_mode in ("tun", "both"):
        auto_route = settings_map.get("tun_auto_route", "true").lower() == "true"
        if not auto_route:
            from app.core.tun import setup_tun
            import app.core.xray as xray_mod
            await setup_tun(
                address=settings_map.get("tun_address", "10.0.0.1/30"),
                mtu=_safe_int(settings_map, "tun_mtu", 9000),
            )
            xray_mod._tun_active = True
        else:
            import app.core.xray as xray_mod
            xray_mod._tun_active = True


@router.post("/stop", status_code=204)
async def stop_proxy(
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    # Deferred for the same reason as the other lifecycle calls: stopping
    # xray severs the operator's own session when the UI is reached
    # through it, so the request would die before it could answer.
    await dispatch_dataplane(background_tasks, "stop")


@router.post("/restart", status_code=204)
async def restart_proxy(
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    await _regenerate_and_write(session)
    settings_map = await _load_settings_map(session)

    # xray first, then nftables — see start_proxy — and both after the
    # response, since a restart drops the caller's own connection.
    await dispatch_dataplane(background_tasks, "restart")

    inbound_mode = settings_map.get("inbound_mode", "tproxy")

    if inbound_mode in ("tun", "both"):
        auto_route = settings_map.get("tun_auto_route", "true").lower() == "true"
        if not auto_route:
            from app.core.tun import setup_tun
            await setup_tun(
                address=settings_map.get("tun_address", "10.0.0.1/30"),
                mtu=_safe_int(settings_map, "tun_mtu", 9000),
            )
        import app.core.xray as xray_mod
        xray_mod._tun_active = True


@router.post("/reload-config", status_code=204)
async def reload_config(
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    """Regenerate xray config, then re-apply the dataplane after answering.

    The regeneration (and its `xray run -test` validation) stays inside the
    request so a bad config still fails loudly; only the process restart is
    deferred.
    """
    await _regenerate_and_write(session)
    await dispatch_dataplane(background_tasks, "reload")


@router.post("/https-cert/reissue", response_model=HttpsCertReissueResult, dependencies=[Depends(lan_change.guard)])
async def reissue_https_cert():
    """Force re-issue of the panel's HTTPS leaf certificate.

    Runs the host's gen-cert.sh with --force (same script install.sh
    uses) and reloads the gateway nginx. Plain HTTP on :80 is
    unaffected, so a failure here can never lock the operator out.
    """
    from app.core.https_cert import https_cert_manager

    try:
        result = await https_cert_manager.reissue()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(e)[:400]) from e
    return HttpsCertReissueResult(
        ok=result.ok, output=result.output,
        nginx_reloaded=result.nginx_reloaded,
    )


# ── Mode ──────────────────────────────────────────────────────────────────────

@router.post("/mode", status_code=204)
async def set_mode(
    body: ModeUpdate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    from app.core.xray import xray_manager

    await _set_setting(session, "mode", body.mode)
    await session.commit()

    # The mode drives BOTH layers: `bypass` flushes nftables and makes
    # config_gen emit a catch-all direct rule. Writing the setting alone
    # left the dataplane on the previous mode while the UI (which reads
    # the setting back) claimed the switch had happened — the two only
    # converged later, as a side effect of some unrelated edit.
    if xray_manager.is_running:
        await _regenerate_and_write(session)
        await dispatch_dataplane(background_tasks, "reload")


# How long to wait for xray's gRPC API after a reload before giving up on
# pinning a circle balancer. Config parse + geo .dat load on a Pi is
# comfortably under this.
_PIN_API_WAIT = 8.0


async def _pin_circle_balancer(session: AsyncSession, node_id: int) -> None:
    """Reconcile a manual activation only if it is still the operator's choice."""
    from app.core import xray_api
    from app.core.config_gen import resolve_active_circle
    from app.models import NodeCircle

    active = await _get_setting(session, "active_node_id")
    if active and active != str(node_id):
        return
    circles = (await session.exec(select(NodeCircle))).all()
    cid, _ = resolve_active_circle(circles, node_id)
    if cid:
        tag, target = f"circle-{cid}", f"node-{node_id}"
        if not await xray_api.balancer_is_pinned(tag, target):
            await xray_api.pin_when_ready(tag, target, wait=_PIN_API_WAIT)


async def _pin_circle_balancer_task(
    node_id: int, previous: Optional[str] = None, previous_pid: Optional[int] = None,
) -> None:
    """Background-task wrapper for `_pin_circle_balancer`.

    Runs after the response, so the request's session is already closed —
    open a fresh one. Queued after the reload task, which is the order
    that matters: the override only sticks once the new xray is up.
    """
    try:
        async with AsyncSession(get_async_engine()) as session:
            await _pin_circle_balancer(session, node_id)
            if previous and previous.isdigit() and await _get_setting(session, "active_node_id") == str(node_id):
                from app.core.connection_history import connection_history
                await connection_history.after_reload(previous_pid, int(previous), node_id, "manual")
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("deferred circle pin failed: %s", exc)


@router.post("/active-node", status_code=204)
async def set_active_node(
    body: ActiveNodeUpdate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    node = await session.get(Node, body.node_id)
    if not node:
        raise HTTPException(404, "Node not found")
    # Flow uniqueness: a node assigned to an extra endpoint can't become
    # the main flow's active node (balancers are exempt by design).
    from app.core.endpoints import flow_for_node
    flow = await flow_for_node(session, body.node_id)
    if flow not in (None, "main flow"):
        raise HTTPException(
            400,
            f"Node {node.name!r} is already assigned to endpoint {flow!r}",
        )
    from app.core.xray import xray_manager
    previous = await _get_setting(session, "active_node_id")
    previous_pid = xray_manager.pid
    await _set_setting(session, "active_node_id", str(body.node_id))
    await session.commit()

    # Switching the active node must actually APPLY it: regenerate the xray
    # config (picks the new active outbound + wires its chain) and hot-reload.
    # Without this the DB flips but xray keeps serving the PREVIOUS node — so
    # activating a WireGuard chain left traffic exiting the old node and the
    # real exit IP never changed, even though the UI showed the new node.
    await _regenerate_and_write(session)
    # Deferred: the reload restarts xray, and this very response travels
    # through it whenever the operator reaches the UI via the box. Doing
    # it inline made the browser show "Network Error" (nginx logged a 499)
    # on a switch that had in fact applied.
    await dispatch_dataplane(background_tasks, "reload")
    background_tasks.add_task(_pin_circle_balancer_task, body.node_id, previous, previous_pid)


# ── Settings ──────────────────────────────────────────────────────────────────

_GEO_SOURCE_KEYS = ("geoip_url", "geosite_url", "geoip_mmdb_url")


def _geo_sources_version(settings: dict[str, str]) -> str:
    sources = [settings.get(key, "") for key in _GEO_SOURCE_KEYS]
    return hashlib.sha256(json.dumps(sources).encode()).hexdigest()


def _custom_geo_sources(settings: dict[str, str]) -> Optional[dict[str, str]]:
    """Only restore complete snapshots. Never merge arbitrary JSON into settings."""
    raw = settings.get("custom_geo_sources")
    if not raw:
        return None
    try:
        sources = json.loads(raw)
    except ValueError:
        return None
    if (not isinstance(sources, dict) or set(sources) != set(_GEO_SOURCE_KEYS)
            or not all(isinstance(url, str) for url in sources.values())
            or not any(url.strip() for url in sources.values())):
        return None
    return sources


@router.get("/settings", response_model=SettingsRead)
async def get_settings(session: AsyncSession = Depends(get_session)):
    m = await _load_settings_map(session)
    active_id: Optional[int] = None
    if m.get("active_node_id"):
        try:
            active_id = int(m["active_node_id"])
        except ValueError:
            pass

    failover_ids: List[int] = []
    if m.get("failover_node_ids"):
        try:
            failover_ids = json.loads(m["failover_node_ids"])
        except (ValueError, json.JSONDecodeError):
            pass

    from app.config import settings as env_settings

    def _int(key: str, default: int) -> int:
        try:
            return int(m.get(key, str(default)))
        except (ValueError, TypeError):
            return default

    # Auto-detect PiTun IP from interface; sync to DB so device_scanner sees it.
    #
    # In router mode the LAN lives on `lan_interface`, and the legacy
    # `interface` key still names whichever NIC the box was installed on —
    # frequently the one now facing the ISP. Reading that here meant every
    # panel poll committed the ISP-assigned WAN address as `gateway_ip`, which
    # the device scanner and the UI both treat as "us on the LAN". The
    # write-back is skipped entirely in router mode: the LAN address is
    # operator-chosen there, not something to be inferred and overwritten.
    router_mode_on = m.get("operating_mode", "gateway") == "router"
    iface = (
        (m.get("lan_interface") or m.get("interface") or env_settings.interface)
        if router_mode_on
        else (m.get("interface") or env_settings.interface)
    )
    detected_ip = _detect_ip(iface)
    effective_ip = detected_ip or m.get("gateway_ip") or env_settings.gateway_ip
    if detected_ip and m.get("gateway_ip") != detected_ip and not router_mode_on:
        row = await session.exec(select(DBSettings).where(DBSettings.key == "gateway_ip"))
        s = row.first()
        if s:
            s.value = detected_ip
        else:
            session.add(DBSettings(key="gateway_ip", value=detected_ip))
        await session.commit()

    # LAN CIDR fallback: prefer DB value (user override or set by an
    # up-to-date installer), then the live interface prefix, then the
    # .env default. We do NOT write the detected CIDR back to DB here —
    # that would silently overwrite a deliberate manual value if the
    # interface ever flips to a different subnet.
    db_cidr = m.get("lan_cidr")
    detected_cidr = _detect_cidr(iface) if not db_cidr else ""
    effective_cidr = db_cidr or detected_cidr or env_settings.lan_cidr

    return SettingsRead(
        mode=m.get("mode", "rules"),
        active_node_id=active_id,
        failover_enabled=m.get("failover_enabled", "false").lower() == "true",
        failover_node_ids=failover_ids,
        # Network — auto-detected gateway_ip synced to DB
        interface=iface,
        gateway_ip=effective_ip,
        lan_cidr=effective_cidr,
        router_ip=m.get("router_ip", ""),
        # Ports
        tproxy_port_tcp=_int("tproxy_port_tcp", 7893),
        tproxy_port_udp=_int("tproxy_port_udp", 7894),
        socks_port=_int("socks_port", 1080),
        http_port=_int("http_port", 8080),
        dns_port=_int("dns_port", 5353),
        dns_mode=m.get("dns_mode", "plain"),
        dns_upstream=m.get("dns_upstream", "8.8.8.8"),
        dns_upstream_secondary=m.get("dns_upstream_secondary") or None,
        dns_fallback=m.get("dns_fallback") or None,
        fakedns_enabled=m.get("fakedns_enabled", "false").lower() == "true",
        fakedns_pool=m.get("fakedns_pool", "198.18.0.0/15"),
        fakedns_pool_size=_int("fakedns_pool_size", 65535),
        dns_sniffing=m.get("dns_sniffing", "true").lower() == "true",
        bypass_cn_dns=m.get("bypass_cn_dns", "false").lower() == "true",
        xray_fragment_enabled=m.get("xray_fragment_enabled", "false").lower() == "true",
        xray_fragment_packets=m.get("xray_fragment_packets", "tlshello"),
        xray_fragment_length=m.get("xray_fragment_length", "100-200"),
        xray_fragment_interval=m.get("xray_fragment_interval", "10-20"),
        bypass_ru_dns=m.get("bypass_ru_dns", "false").lower() == "true",
        bypass_private=m.get("bypass_private", "true").lower() == "true",
        log_level=m.get("log_level", "warning"),
        geoip_url=m.get("geoip_url", ""),
        geosite_url=m.get("geosite_url", ""),
        geoip_mmdb_url=m.get("geoip_mmdb_url") or None,
        has_custom_geo_profile=_custom_geo_sources(m) is not None,
        geo_sources_version=_geo_sources_version(m),
        inbound_mode=m.get("inbound_mode", "tproxy"),
        tun_address=m.get("tun_address", "10.0.0.1/30"),
        tun_mtu=_int("tun_mtu", 9000),
        tun_stack=m.get("tun_stack", "system"),
        tun_auto_route=m.get("tun_auto_route", "true").lower() == "true",
        tun_strict_route=m.get("tun_strict_route", "true").lower() == "true",
        block_quic=m.get("block_quic", "true").lower() == "true",
        kill_switch=m.get("kill_switch", "false").lower() == "true",
        auto_restart_xray=m.get("auto_restart_xray", "true").lower() == "true",
        dns_query_log_enabled=m.get("dns_query_log_enabled", "false").lower() == "true",
        device_routing_mode=m.get("device_routing_mode", "all"),
        operating_mode=m.get("operating_mode", "gateway"),
        wan_interface=m.get("wan_interface", ""),
        lan_interface=m.get("lan_interface", ""),
        dhcp_enabled=(m.get("dhcp_enabled", "true").lower() == "true"),
        dhcp_pool_start=m.get("dhcp_pool_start", ""),
        dhcp_pool_end=m.get("dhcp_pool_end", ""),
        dhcp_lease_hours=_safe_int(m, "dhcp_lease_hours", 12),
        wifi_enabled=(m.get("wifi_enabled", "false").lower() == "true"),
        lan_extra_interfaces=m.get("lan_extra_interfaces", ""),
        wan_admin_access=m.get("wan_admin_access", "false").lower() == "true",
        wan_ssh_access=m.get("wan_ssh_access", "false").lower() == "true",
        wan_allow_tcp=m.get("wan_allow_tcp", ""),
        wan_allow_udp=m.get("wan_allow_udp", ""),
        wifi_ssid=m.get("wifi_ssid") or "PiTun",
        wifi_country=m.get("wifi_country", ""),
        wifi_band=m.get("wifi_band", "2.4"),
        wifi_channel=_safe_int(m, "wifi_channel", 0),
        wifi_channel_5=_safe_int(m, "wifi_channel_5", 0),
        wifi_security=m.get("wifi_security", "wpa2"),
        wifi_hidden=(m.get("wifi_hidden", "false").lower() == "true"),
        wan_mode=m.get("wan_mode", "dhcp"),
        wan_vlan_id=_safe_int(m, "wan_vlan_id", 0),
        wan_mac_clone=m.get("wan_mac_clone", ""),
        wan_static_address=m.get("wan_static_address", ""),
        wan_static_gateway=m.get("wan_static_gateway", ""),
        wan_static_dns=m.get("wan_static_dns", ""),
        wan_pppoe_user=m.get("wan_pppoe_user", ""),
        wan_pppoe_service=m.get("wan_pppoe_service", ""),
        disable_ipv6=ipv6.requested(m),
        dns_over_tcp=_detect_resolv_use_vc(m.get("dns_over_tcp", "false").lower() == "true"),
        health_interval=_int("health_interval", env_settings.health_interval),
        health_timeout=_int("health_timeout", env_settings.health_timeout),
        health_full_check_interval=_int("health_full_check_interval", 300),
        # GeoScheduler knobs — read from DB (init_default_settings seeds them).
        # Pydantic defaults would mask whatever the user actually picked,
        # so the fall-through value matches the seed defaults.
        geo_auto_update=m.get("geo_auto_update", "true").lower() == "true",
        geo_update_interval_days=_int("geo_update_interval_days", 1),
        geo_update_window_start=_int("geo_update_window_start", 4),
        geo_update_window_end=_int("geo_update_window_end", 6),
        timezone=m.get("timezone", "UTC"),
        # LAN proxy auth (since v1.3.0-beta.6) — single (user, pass)
        # pair shared by the SOCKS5 and HTTP inbounds. Plaintext on
        # the wire by design (LAN-intruder threat model).
        xui_panel_bypass=m.get("xui_panel_bypass", "false").lower() == "true",
        chain_drift_check=m.get("chain_drift_check", "true").lower() == "true",
        circle_http_probe=m.get("circle_http_probe", "true").lower() == "true",
        lan_proxy_auth_enabled=m.get("lan_proxy_auth_enabled", "false").lower() == "true",
        lan_proxy_auth_user=m.get("lan_proxy_auth_user", ""),
        lan_proxy_auth_pass=m.get("lan_proxy_auth_pass", ""),
        **{
            key: _safe_int(m, key, default)
            for key, default in (
                ("xray_handshake", 10), ("xray_conn_idle", 3600),
                ("xray_uplink_only", 0), ("xray_downlink_only", 0),
                ("xray_tcp_keepalive_idle", 100),
                ("xray_tcp_keepalive_interval", 15),
            )
        },
    )


@router.get("/connections/live")
async def get_live_connections():
    from app.core.connection_history import connection_history
    from app.core.endpoint_manager import endpoint_manager
    from app.core.xray import xray_manager
    snapshot = connection_history.live(xray_manager.pid)
    snapshot["endpoints"] = endpoint_manager.live(snapshot["ts"])
    return snapshot


@router.get("/connections/history")
async def get_connection_history(
    period: Literal["15m", "1h", "24h", "7d"] = "15m",
    node_id: Optional[int] = None,
    session: AsyncSession = Depends(get_session),
):
    from app.core.connection_history import connection_history
    if node_id is not None and not 0 < node_id < 2**63:
        raise HTTPException(422, "Invalid node ID")
    return await connection_history.history(session, period, node_id)


@router.get("/stats")
async def get_traffic_stats():
    from app.core.stats import get_outbound_stats
    return await get_outbound_stats()


_metrics_cache: dict = {"period": "", "ts": 0.0, "data": []}
_METRICS_CACHE_TTL = 30.0  # seconds


@router.get("/metrics")
async def get_system_metrics(
    period: str = "1h",
    session: AsyncSession = Depends(get_session),
):
    """System metrics for dashboard charts.

    period: 15m, 1h, 3h, 6h, 12h, 1d, 3d
    """
    import time
    from datetime import datetime, timedelta, timezone
    from app.models import SystemMetric

    # Simple in-memory cache — avoids repeated DB queries from multiple clients
    now = time.monotonic()
    if _metrics_cache["period"] == period and (now - _metrics_cache["ts"]) < _METRICS_CACHE_TTL:
        return _metrics_cache["data"]

    multipliers = {
        "15m": timedelta(minutes=15),
        "1h": timedelta(hours=1),
        "3h": timedelta(hours=3),
        "6h": timedelta(hours=6),
        "12h": timedelta(hours=12),
        "1d": timedelta(days=1),
        "3d": timedelta(days=3),
    }
    delta = multipliers.get(period, timedelta(hours=1))
    since = datetime.now(timezone.utc) - delta

    rows = (await session.exec(
        select(SystemMetric)
        .where(SystemMetric.ts >= since)
        .order_by(SystemMetric.ts)
    )).all()

    # Downsample to at most ~300 points — SVG charts choke on thousands of
    # path points (Firefox STATUS_BREAKPOINT on re-render).
    _MAX_POINTS = 300
    if len(rows) > _MAX_POINTS:
        step = len(rows) // _MAX_POINTS + 1
        rows = rows[::step]

    result = [
        {
            "ts": r.ts.strftime("%Y-%m-%dT%H:%M:%SZ") if r.ts else None,
            "cpu": r.cpu_percent,
            "ram_used": r.ram_used_mb,
            "ram_total": r.ram_total_mb,
            "disk_used": r.disk_used_gb,
            "disk_total": r.disk_total_gb,
            "net_sent": r.net_sent_bytes,
            "net_recv": r.net_recv_bytes,
        }
        for r in rows
    ]

    _metrics_cache["period"] = period
    _metrics_cache["ts"] = now
    _metrics_cache["data"] = result
    return result


@router.get("/settings/network-setup")
async def network_setup_dismissed(session: AsyncSession = Depends(get_session)) -> bool:
    return await _get_setting(session, "network_setup_dismissed") == "true"


@router.put("/settings/network-setup", status_code=204)
async def dismiss_network_setup(session: AsyncSession = Depends(get_session)):
    """Dismiss the automatic wizard for this box without applying any network settings."""
    from sqlalchemy.dialects.sqlite import insert

    # Two browsers can import the same legacy preference concurrently.
    await session.exec(insert(DBSettings).values(
        key="network_setup_dismissed", value="true",
    ).on_conflict_do_update(index_elements=["key"], set_={"value": "true"}))
    await session.commit()


@router.put("/settings/gateway-lan", status_code=204)
async def update_gateway_lan(body: GatewayLanUpdate, session: AsyncSession = Depends(get_session)):
    """Save PiTun's Gateway LAN from an IPv4 already configured on the host."""
    if (await _get_setting(session, "operating_mode") or "gateway") != "gateway":
        raise HTTPException(409, "Gateway LAN can only be configured in Gateway mode.")
    if body.interface != body.lan_interface:
        raise HTTPException(422, "Interface and LAN Interface must match in Gateway mode.")

    address, prefix = await asyncio.to_thread(read_interface_address, body.interface)
    if not address or prefix is None:
        raise HTTPException(422, "The selected interface has no usable IPv4 address.")
    live = IPv4Interface(f"{address}/{prefix}")
    if not 0 < live.ip.packed[0] < 224 or live.ip.is_loopback or live.ip.is_link_local:
        raise HTTPException(422, "Select an interface with a usable LAN IPv4 address.")
    if body.gateway_ip != live.ip or body.lan_cidr != live.network:
        raise HTTPException(409, "The IPv4 address or LAN subnet has changed. Check the interface again.")

    if body.router_ip is not None:
        # A wizard snapshot can go stale between preview and confirmation.
        from app.core.network_config import read_default_route

        subnet = live.network
        reserved = {subnet.network_address, subnet.broadcast_address}
        if (subnet.prefixlen < 1 or subnet.prefixlen > 30 or live.ip in reserved
                or body.router_ip not in subnet or body.router_ip in reserved
                or body.router_ip == live.ip or body.router_ip.is_loopback
                or body.router_ip.is_link_local or body.router_ip.is_multicast
                or body.router_ip.is_reserved or body.router_ip.packed[0] == 0):
            raise HTTPException(422, "Choose distinct usable LAN and router addresses in the same subnet.")
        route = await asyncio.to_thread(read_default_route)
        if route != (body.interface, str(body.router_ip)):
            raise HTTPException(409, "Default route changed. Check the network again.")

    for key, value in body.model_dump(mode="json", exclude_none=True).items():
        await _set_setting(session, key, value)
    await session.commit()


@router.patch("/settings", status_code=204, dependencies=[Depends(lan_change.guard)])
async def update_settings(body: SettingsUpdate, session: AsyncSession = Depends(get_session)):
    patches = body.model_dump(exclude_unset=True)

    # Xray policy bounds. These knobs are easy to get wrong and the
    # symptom of a bad value (`connIdle: 30`) looks like a flaky network,
    # not a misconfiguration — so reject out-of-range values at the API
    # boundary with a message that says what the range is.
    from app.core.xray_policy import BOUNDS as _POLICY_BOUNDS

    for key, (low, high) in _POLICY_BOUNDS.items():
        value = patches.get(key)
        if value is None:
            continue
        if not (low <= int(value) <= high):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{key} must be between {low} and {high} seconds "
                    f"(got {value})."
                ),
            )

    # LAN proxy auth invariant — when the user enables auth, both
    # username and password must be non-empty. Validate against the
    # *post-merge* state: if the patch flips `_enabled=true` but
    # doesn't ship creds, fall back to the existing DB values; if
    # those are also empty, reject with 400 (rather than letting
    # config_gen blow up on the next start_proxy call with a
    # confusing ValueError).
    if patches.get("lan_proxy_auth_enabled") is True:
        existing = {r.key: r.value for r in (await session.exec(select(DBSettings))).all()}
        new_user = (
            patches.get("lan_proxy_auth_user")
            if patches.get("lan_proxy_auth_user") is not None
            else existing.get("lan_proxy_auth_user", "")
        )
        new_pass = (
            patches.get("lan_proxy_auth_pass")
            if patches.get("lan_proxy_auth_pass") is not None
            else existing.get("lan_proxy_auth_pass", "")
        )
        if not (new_user or "").strip() or not new_pass:
            raise HTTPException(
                status_code=400,
                detail=(
                    "LAN proxy auth requires both `lan_proxy_auth_user` "
                    "and `lan_proxy_auth_pass` to be non-empty when "
                    "`lan_proxy_auth_enabled=true`."
                ),
            )

    # Snapshot `inbound_mode` BEFORE the patch so we can roll back if
    # the new value generates an invalid xray config. Without this, the
    # PATCH would persist e.g. `inbound_mode=tun` even though xray
    # rejects the resulting config — the UI then shows "TUN" selected
    # but the runtime keeps the old mode. See backlog item 1 in
    # notes.md ("TUN/Both silently bricks proxy"). The snapshot is
    # cheap: a single Settings row read.
    # Router mode needs a WAN and a LAN. Refuse it on hardware that has only
    # one physical NIC — the UI hides the option there, but the API is the
    # real gate: accepting it would leave a setting the dataplane can never
    # honour, and (once phases 1-2 land) could take the box off the network.
    if patches.get("operating_mode") == "router":
        from app.core.network_config import list_interfaces
        nics = list_interfaces()
        if len(nics) < 2:
            raise HTTPException(
                400,
                f"Router mode needs at least 2 physical network interfaces; "
                f"this box has {len(nics)}"
                + (f" ({', '.join(n['name'] for n in nics)})" if nics else "")
                + ". Keep 'gateway' mode: devices point their gateway at PiTun "
                  "and your existing router keeps doing DHCP and NAT.",
            )
    if patches.get("operating_mode") not in (None, "gateway", "router"):
        raise HTTPException(400, "operating_mode must be 'gateway' or 'router'")

    # Port roles. Validated whenever either role is being set, and again as a
    # completeness check when router mode is switched on — a router with no
    # WAN, or with one port doing both jobs, is not a configuration we should
    # ever persist and then try to apply.
    if any(k in patches for k in (
        "wan_interface", "lan_interface", "lan_extra_interfaces",
        "operating_mode", "wifi_enabled", "wifi_band", "wifi_channel", "wifi_channel_5",
    )):
        from app.core.network_config import list_interfaces, wifi_capabilities

        async def _current(key: str) -> str:
            row = (await session.exec(
                select(DBSettings).where(DBSettings.key == key)
            )).first()
            return row.value if row else ""

        wan = patches.get("wan_interface")
        lan = patches.get("lan_interface")
        wan = await _current("wan_interface") if wan is None else wan
        lan = await _current("lan_interface") if lan is None else lan
        mode = patches.get("operating_mode")
        if mode is None:
            mode = await _current("operating_mode") or "gateway"

        extras_raw = patches.get("lan_extra_interfaces")
        if extras_raw is None:
            extras_raw = await _current("lan_extra_interfaces")
        extras = [p for p in (extras_raw or "").replace(",", " ").split() if p]
        members = ([lan] if lan else []) + [p for p in extras if p != lan]

        # Leaving router mode is never blocked. These checks describe what a
        # working router needs; a box on its way back to gateway needs none of
        # it, and refusing the request because the stored router config no
        # longer validates is how an operator gets stranded — which is exactly
        # what happened once the LAN ports were bridged and stopped looking
        # like standalone role candidates. Gateway is the safe resting state
        # and nothing may stand between the operator and it.
        if patches.get("operating_mode") == "gateway":
            pass
        elif wan or lan:
            names = {i["name"] for i in list_interfaces()}
            for role, value in (("wan_interface", wan), ("lan_interface", lan)):
                if value and value not in names:
                    raise HTTPException(
                        400,
                        f"{role} '{value}' is not a physical interface on this box "
                        f"({', '.join(sorted(names)) or 'none detected'})",
                    )
            if wan and lan and wan == lan:
                raise HTTPException(
                    400,
                    f"WAN and LAN cannot be the same port ('{wan}') — router mode "
                    "needs one port facing the ISP and another facing the network.",
                )

            # Extra LAN ports. They get bridged into one segment with the
            # primary, so every one of them must be a real port on this box
            # and none of them may be the uplink — bridging the WAN into the
            # LAN would put the ISP and the home network on one wire.
            for value in extras:
                if value not in names:
                    raise HTTPException(
                        400,
                        f"LAN port '{value}' is not a physical interface on this "
                        f"box ({', '.join(sorted(names)) or 'none detected'})",
                    )
                if wan and value == wan:
                    raise HTTPException(
                        400,
                        f"'{value}' is the uplink. Bridging it into the LAN would "
                        f"put the ISP and your network on the same segment.",
                    )
            radios = [p for p in members if wifi_capabilities(p)["wireless"]]
            band = patches.get("wifi_band") or await _current("wifi_band") or "2.4"
            enabled = patches.get("wifi_enabled")
            if enabled is None:
                enabled = await _current("wifi_enabled") == "true"
            dual = enabled and band == "dual"
            if len(radios) > (2 if dual else 1):
                raise HTTPException(400, "Select dual band for two LAN radios, or remove the extra radio.")
            if dual:
                from app.core.wifi_analysis import dual_plan
                try:
                    await asyncio.to_thread(dual_plan, radios, wan,
                        int(patches.get("wifi_channel", await _current("wifi_channel")) or 0),
                        int(patches.get("wifi_channel_5", await _current("wifi_channel_5")) or 0))
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from exc
            elif enabled and patches.get("wifi_channel"):
                from app.core import wifi
                if patches["wifi_channel"] not in (wifi._CHANNELS_24 if band == "2.4" else wifi._CHANNELS_5):
                    raise HTTPException(400, "Channel does not match the Wi-Fi band.")
            # Serving the LAN over WiFi means running an access point, which
            # only some radios can do. Catch it here rather than at hostapd
            # start, which happens after the working setup is torn down.
            # One radio cannot be an access point and a client at the same
            # time. Different netdevs on the SAME phy look like separate
            # interfaces but share the hardware, so comparing names isn't
            # enough — compare the phy behind them.
            if wan and lan:
                from app.core.network_config import _phy_for
                wan_phy, lan_phy = _phy_for(wan), _phy_for(lan)
                if wan_phy and (wan_phy == lan_phy or any(wan_phy == _phy_for(p) for p in radios)):
                    raise HTTPException(
                        400,
                        f"'{wan}' and '{lan}' are the same radio ({wan_phy}). One "
                        "adapter cannot be an access point for the LAN and a "
                        "client on the WAN at once — use separate hardware for "
                        "the two roles.",
                    )
            if lan:
                cap = wifi_capabilities(lan)
                if cap["wireless"] and cap["ap_capable"] is False:
                    raise HTTPException(
                        400,
                        f"'{lan}' is a client-only wireless adapter — it cannot serve "
                        "the LAN. Use a wired port for LAN, or a WiFi adapter that "
                        "supports AP mode.",
                    )
                if cap["wireless"] and cap["ap_capable"] is None:
                    raise HTTPException(
                        400,
                        f"Cannot confirm '{lan}' supports AP mode: {cap['detail']}. "
                        "Resolve that before assigning it as the LAN port.",
                    )

        # Enabling WiFi on a wired LAN port is refused here rather than by
        # apply(): apply() checks it *inside* the block that rolls everything
        # back, so the same mistake would drop NAT, DHCP and the uplink on a
        # working router before returning the error.
        wifi_on = patches.get("wifi_enabled")
        if wifi_on is None:
            wifi_on = (await _current("wifi_enabled")).lower() == "true"
        if wifi_on and lan:
            from app.core.network_config import is_wireless
            # Any LAN member may be the radio, not just the primary. The
            # natural multi-port setup is a wired port carrying the address
            # with the radio bridged alongside it — refusing that would rule
            # out the configuration this feature exists for.
            if not any(is_wireless(p) for p in members):
                raise HTTPException(
                    400,
                    f"WiFi is enabled but none of the LAN ports "
                    f"({', '.join(members)}) is a wireless adapter. Add the "
                    f"radio to the LAN, or turn WiFi off.",
                )

        if mode == "router" and (not wan or not lan):
            missing = " and ".join(
                r for r, v in (("a WAN port", wan), ("a LAN port", lan)) if not v
            )
            raise HTTPException(
                400, f"Router mode needs {missing} assigned before it can be enabled.",
            )

    inbound_mode_was = None
    if "inbound_mode" in patches and patches["inbound_mode"] is not None:
        existing_row = (await session.exec(
            select(DBSettings).where(DBSettings.key == "inbound_mode")
        )).first()
        inbound_mode_was = existing_row.value if existing_row else "tproxy"

    # Secrets the API never returns. The UI renders them as empty fields
    # meaning "leave as-is", so an empty value here is the *absence* of an
    # edit, not a request to clear one. Writing it through would destroy a
    # working WPA key or ISP password with no way to recover it from the
    # panel — and then fail the next apply on the blank value.
    _WRITE_ONLY_SECRETS = {"wifi_passphrase", "wan_pppoe_password"}

    # What the settings actually looked like before this request. Used below to
    # tell a real change from a save that rewrites the same values: applying
    # router mode tears the bridge down and rebuilds it, restarts hostapd and
    # dnsmasq, and drops every client connection on the LAN. Doing that for a
    # no-op is how a settings save kicked everyone off a working router — and
    # re-armed the confirm window, so a box nobody thought to confirm again
    # reverted three minutes later.
    _before = {r.key: r.value for r in (await session.exec(select(DBSettings))).all()}

    # The UI owns the preset registry. Keep the last custom set on the box,
    # in the same transaction as the switch. Inactive URLs can contain tokens.
    geo_action = patches.pop("geo_profile_action", None)
    expected_geo_version = patches.pop("expected_geo_version", None)
    if expected_geo_version is not None and expected_geo_version != _geo_sources_version(_before):
        raise HTTPException(409, "Geo sources changed. Refresh before switching profiles.")
    if geo_action == "remember":
        if not all(patches.get(key) is not None for key in _GEO_SOURCE_KEYS):
            raise HTTPException(400, "A profile switch requires all three sources.")
        current = {key: _before.get(key, "") for key in _GEO_SOURCE_KEYS}
        if any(url.strip() for url in current.values()):
            await _set_setting(session, "custom_geo_sources", json.dumps(current))
    elif geo_action == "restore":
        if any(key in patches for key in _GEO_SOURCE_KEYS):
            raise HTTPException(400, "Restore the custom profile without overriding its sources.")
        saved = _custom_geo_sources(_before)
        if saved is None:
            raise HTTPException(409, "No custom geo profile is available.")
        patches.update(saved)

    # Take ownership only after the operator explicitly saves the WAN choice.
    # A legacy DHCP default must not renumber the management port at boot.
    retry_dhcp = False
    if (patches.get("wan_mode") == "dhcp"
            and patches.get("operating_mode", _before.get("operating_mode")) == "router"):
        from app.core import wan as wan_mod
        device = patches.get("wan_interface") or _before.get("wan_interface", "")
        if device:
            vlan = int(patches.get("wan_vlan_id") or 0) if "wan_vlan_id" in patches else int(_before.get("wan_vlan_id") or 0)
            link = f"{device}.{vlan}" if vlan else device
            try:
                retry_dhcp = not await asyncio.to_thread(wan_mod.dhcp_ready, link)
                if retry_dhcp and await asyncio.to_thread(wan_mod.detect_manager) != "networkmanager":
                    raise HTTPException(400, "Configure DHCP on the WAN interface in the host OS or use NetworkManager.")
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise HTTPException(503, "Could not check WAN DHCP. Retry when the host network is ready.") from exc
            await _set_setting(session, "wan_manage_dhcp", "true")
    elif patches.get("wan_mode") in ("static", "pppoe"):
        await _set_setting(session, "wan_manage_dhcp", "false")

    def _as_stored(value) -> str:
        if isinstance(value, bool):
            return str(value).lower()
        return json.dumps(value) if isinstance(value, list) else str(value)

    from app.core import router_watchdog
    wifi_trial = False
    if _before.get("operating_mode") == "router" and patches.get("operating_mode", "router") == "router":
        changes = {key for key, value in patches.items() if value is not None
                   and not (key in _WRITE_ONLY_SECRETS and value == "")
                   and _as_stored(value) != _before.get(key, "")}
        if _before.get(router_watchdog.WIFI_TRIAL) and changes:
            raise HTTPException(409, "Confirm the Wi-Fi change before making another change.")
        if (not retry_dhcp and changes <= router_watchdog.WIFI_KEYS
                and changes & {"wifi_band", "wifi_channel", "wifi_channel_5", "lan_extra_interfaces"}
                and (_before.get("wifi_enabled") == "true" or patches.get("wifi_enabled"))):
            if _before.get(router_watchdog.PENDING_KEY):
                raise HTTPException(409, "Confirm the previous router settings first.")
            await router_watchdog.stage_wifi(session, {k: _before.get(k, "") for k in changes})
            wifi_trial = True
    for key, value in patches.items():
        if value is None:
            continue
        if key in _WRITE_ONLY_SECRETS and value == "":
            continue
        if key == "failover_node_ids":
            await _set_setting(session, key, json.dumps(value))
        elif isinstance(value, bool):
            await _set_setting(session, key, str(value).lower())
        elif isinstance(value, int):
            await _set_setting(session, key, str(value))
        else:
            await _set_setting(session, key, str(value))
    await session.commit()

    # Post-commit pre-flight for inbound_mode changes. We commit first
    # (so the helper that loads settings_map sees the new value), then
    # generate + validate. On failure, rewrite the row back to its old
    # value and raise 400 — the UI's mutation will surface the error
    # and stay on the previous mode. xray-side state is untouched
    # because we never restarted it (writing config.json is harmless
    # if xray isn't reloaded).
    if (
        inbound_mode_was is not None
        and str(patches.get("inbound_mode")) != inbound_mode_was
    ):
        from app.core.config_gen import (
            generate_config, write_config,
            _diagnose_empty_stderr, _xray_version,
        )
        from pathlib import Path
        from app.config import settings as app_settings

        # Generate a candidate config under the new mode. We can't
        # simply call _regenerate_and_write because that path triggers
        # self-healing of geo rules — orthogonal to mode validation
        # and would mask the real "this mode is unsupported" error.
        settings_map = await _load_settings_map(session)
        active_id_str = settings_map.get("active_node_id", "")
        active_node = None
        if active_id_str:
            try:
                active_node = await session.get(Node, int(active_id_str))
            except ValueError:
                pass
        all_nodes = list((await session.exec(select(Node).where(Node.enabled == True))).all())
        rules = list((await session.exec(select(RoutingRule).where(RoutingRule.enabled == True))).all())
        dns_rules = list((await session.exec(select(DNSRule).where(DNSRule.enabled == True))).all())
        balancer_groups = list((await session.exec(select(BalancerGroup))).all())
        from app.core.config_gen import collect_routing_set_context
        routing_sets, device_set_macs = await collect_routing_set_context(session)
        candidate = generate_config(
            active_node, all_nodes, rules,
            settings_map.get("mode", "rules"),
            settings_map, dns_rules, balancer_groups,
            routing_sets=routing_sets, device_set_macs=device_set_macs,
            mac_routes=await MacRouting.load(session, rules, device_set_macs, settings_map),
        )

        # In-process pre-flight: write to a tmp path and run xray -test
        # there. NOT the real config.json — we don't want a successful
        # write that gets overridden on rollback.
        ok = True
        diag = "unknown error"
        try:
            if Path(app_settings.xray_binary).exists():
                tmp_path = f"{app_settings.xray_config_path}.candidate"
                import json as _json
                Path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
                with open(tmp_path, "w") as f:
                    _json.dump(candidate, f, indent=2)
                proc = await asyncio.create_subprocess_exec(
                    app_settings.xray_binary, "run", "-test", "-config", tmp_path,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                _, stderr = await asyncio.wait_for(proc.communicate(), timeout=10)
                Path(tmp_path).unlink(missing_ok=True)
                if proc.returncode != 0:
                    ok = False
                    stderr_text = stderr.decode(errors="replace").strip()
                    if not stderr_text:
                        ver = await _xray_version()
                        diag = _diagnose_empty_stderr(
                            xray_version=ver,
                            inbound_mode=patches.get("inbound_mode"),
                            config=candidate,
                        )
                    else:
                        diag = stderr_text.splitlines()[-1][:300]
        except Exception as exc:  # noqa: BLE001
            # Pre-flight failure due to binary missing / hung etc is
            # advisory only — let the value through. Same policy as
            # `write_config` (advisory pre-flight).
            import logging
            logging.getLogger(__name__).debug(
                "inbound_mode pre-flight skipped: %s", exc,
            )

        if not ok:
            # Roll back the inbound_mode row + commit so DB reflects
            # reality. Other patched keys stay applied (they didn't
            # cause the failure).
            await _set_setting(session, "inbound_mode", inbound_mode_was)
            await session.commit()
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Inbound mode '{patches['inbound_mode']}' produces an "
                    f"invalid xray config — change reverted. "
                    f"Details: {diag}"
                ),
            )

    # Reconcile router mode with the dataplane. Runs whenever anything it
    # depends on moved — including a switch back to gateway, which has to tear
    # the router rules down rather than leave them applied under a mode that
    # says they aren't.
    #
    # A failure here reverts `operating_mode` to gateway before surfacing the
    # error: the orchestrator has already rolled the dataplane back, so
    # leaving the setting saying "router" would mean the UI claims a mode the
    # box isn't in, and the next boot would retry a config we know fails.
    # Every key router_mode.apply() reads. Omitting the wifi_*/wan_* ones meant
    # a WiFi-only or WAN-only save persisted, returned 200 and regenerated
    # nothing — an operator rotating a leaked WPA passphrase would believe the
    # old one was dead while the AP kept serving it.
    _ROUTER_KEYS = {
        "operating_mode", "wan_interface", "lan_interface",
        "dhcp_enabled", "dhcp_pool_start", "dhcp_pool_end", "dhcp_lease_hours",
        "wifi_enabled", "wifi_ssid", "wifi_passphrase", "wifi_country",
        "wifi_band", "wifi_channel", "wifi_channel_5", "wifi_security", "wifi_hidden",
        "lan_extra_interfaces",
        "wan_admin_access", "wan_ssh_access", "wan_allow_tcp", "wan_allow_udp",
        "wan_mode", "wan_vlan_id", "wan_mac_clone",
        "wan_static_address", "wan_static_gateway", "wan_static_dns",
        "wan_pppoe_user", "wan_pppoe_password", "wan_pppoe_service",
    }
    # Only keys whose value actually moved. A save that rewrites what was
    # already there must not touch the network: rebuilding the dataplane is
    # indistinguishable, from a client's point of view, from the router going
    # down and coming back.
    _router_changed = {
        k for k in _ROUTER_KEYS & set(patches)
        if patches[k] is not None
        and not (k in _WRITE_ONLY_SECRETS and patches[k] == "")
        and _as_stored(patches[k]) != _before.get(k, "")
    }
    if retry_dhcp:
        _router_changed.add("wan_mode")
    if _router_changed:
        logger.info("Router settings changed: %s — reconciling dataplane",
                    ", ".join(sorted(_router_changed)))
        from app.core import router_mode, router_watchdog
        going_router = (
            patches.get("operating_mode") == "router"
            or (patches.get("operating_mode") is None
                and (await _get_setting(session, "operating_mode")) == "router")
        )
        # Armed BEFORE the apply, not after. The watchdog exists for applies
        # that wedge the box — and those are exactly the ones that never reach
        # a line after `apply()`. Arming afterwards meant the rescue timer was
        # set only for applies that didn't need it, while a wedging one left
        # nothing pending, so `recover_on_boot()` found nothing to undo and the
        # boot reconcile re-applied the same broken config forever.
        #
        # Arming early is harmless if the apply then fails: teardown has
        # already run, and the disarm below clears the window.
        if going_router and not wifi_trial:
            await router_watchdog.arm(session)
        try:
            result = await router_mode.apply(session)
            # Switching back to gateway is the safe direction — no undo timer,
            # and any window left over from a previous attempt is cleared so
            # the banner doesn't keep counting down against a gateway box.
            if result.get("mode") != "router":
                await router_watchdog.confirm(session)
        except router_mode.RouterModeError as exc:
            if wifi_trial:
                try:
                    await router_watchdog.restore_wifi(session)
                except Exception:
                    logger.exception("Could not restart the previous Wi-Fi configuration")
                    raise HTTPException(503, "Previous Wi-Fi settings restored, but the router could not start.") from exc
                raise HTTPException(400, "Wi-Fi could not start. Previous settings restored.") from exc
            # Unconditional: apply() has already torn the dataplane down, so
            # the box IS in gateway mode. Gating this on "did this request set
            # the mode" left a row saying "router" over a gateway dataplane
            # whenever some other router key triggered the failure — and the
            # boot reconcile then repeated the same failure forever.
            await _set_setting(session, "operating_mode", "gateway")
            # The dataplane is already back in gateway, so a pending window
            # would only fire an alarming "reverted automatically" event
            # against a box that is already safe.
            await router_watchdog.confirm(session)
            await session.commit()
            raise HTTPException(
                400,
                f"Router mode could not be applied — the box stays in gateway "
                f"mode and the network was left as it was. {exc}",
            )

    if patches.get("disable_ipv6") is not None:
        policy = await _load_settings_map(session)
        if not await ipv6.apply_async(policy, explicit=True):
            raise HTTPException(503, "Settings saved, but IPv6 policy is incomplete. Check Diagnostics.")

    # Apply DNS over TCP toggle via bind-mounted host /etc/resolv.conf
    if "dns_over_tcp" in patches:
        try:
            with open(_HOST_RESOLV) as f:
                lines = [l for l in f.read().splitlines() if "use-vc" not in l]
            if patches["dns_over_tcp"]:
                lines.append("options use-vc")
            with open(_HOST_RESOLV, "w") as f:
                f.write("\n".join(lines) + "\n")
        except Exception:
            pass

    # Apply host fallback DNS additively (NM / systemd-resolved /
    # resolv.conf depending on what the host runs). Non-destructive —
    # keeps the DHCP/router DNS primary, appends our fallbacks.
    if "host_fallback_dns" in patches:
        try:
            from app.core.network_apply import apply_host_fallback_dns
            raw = str(patches["host_fallback_dns"] or "")
            servers = [s.strip() for s in raw.split(",") if s.strip()]
            apply_host_fallback_dns(servers)
        except Exception as exc:
            logger.warning("host_fallback_dns apply failed: %s", exc)

    # LAN proxy auth changes affect the running xray config (SOCKS +
    # HTTP inbounds get `accounts` injected/removed). Reload xray on
    # the fly so the user sees the change without going to /restart —
    # they toggle this from the Dashboard inline UI and expect
    # immediate effect. Skipped silently if xray isn't running.
    if "device_routing_mode" in patches and patches["device_routing_mode"] != _before.get("device_routing_mode", "all"):
        await refresh_device_filters(session, mode_changed=True)
    elif "xui_panel_bypass" in patches:
        await refresh_panel_bypass(session)

    lan_auth_keys = {
        "lan_proxy_auth_enabled",
        "lan_proxy_auth_user",
        "lan_proxy_auth_pass",
    }
    # Passive counters work independently of automatic failover. Changing the
    # check policy no longer needs to restart Xray or break existing sessions.
    monitor_changed = patches.get("log_level") is not None and patches["log_level"] != _before.get("log_level", "warning")
    if monitor_changed:
        from app.core.endpoint_manager import endpoint_manager
        endpoint_manager.set_log_visibility(patches["log_level"])
    if patches.keys() & lan_auth_keys or monitor_changed:
        try:
            from app.core.xray import xray_manager
            if xray_manager.is_running:
                await _regenerate_and_write(session)
                await xray_manager.reload()
        except Exception as exc:
            # Log and continue — the next manual /start will pick up
            # the new creds anyway. Don't 500 the PATCH because reload
            # races with another lifecycle event.
            import logging
            logging.getLogger(__name__).warning(
                "Settings applied but xray reload failed: %s", exc,
            )


# ── Internal helpers ──────────────────────────────────────────────────────────

async def _build_config(session: AsyncSession, *, skip_rules: frozenset[int] = frozenset()) -> dict:
    from app.core.config_gen import generate_config, collect_routing_set_context, ConfigRejected
    from app.core.recovery import invalid_rules

    settings_map = await _load_settings_map(session)
    mode = settings_map.get("mode", "rules")
    active_id_str = settings_map.get("active_node_id", "")
    active_node = None
    if active_id_str:
        try:
            active_node = await session.get(Node, int(active_id_str))
        except ValueError:
            pass

    all_nodes = list((await session.exec(select(Node).where(Node.enabled == True))).all())
    rules = list((await session.exec(select(RoutingRule).where(RoutingRule.enabled == True))).all())
    dns_rules = list((await session.exec(select(DNSRule).where(DNSRule.enabled == True))).all())
    balancer_groups = list((await session.exec(select(BalancerGroup))).all())
    routing_sets, device_set_macs = await collect_routing_set_context(session)
    from app.models import NodeCircle
    from app.core.config_gen import resolve_active_circle
    circles = list((await session.exec(select(NodeCircle))).all())
    active_circle_id, active_circle_node_ids = resolve_active_circle(
        circles, active_node.id if active_node else None
    )
    if settings_map.get("log_level", "warning") == "warning":
        # Xray emits dial failures at Info. Only the child process needs this
        # level. The reader filters it before the UI and DNS collectors.
        settings_map = {**settings_map, "log_level": "info"}
    rules = [r for r in rules if r.id not in skip_rules]
    invalid = invalid_rules(rules)
    if invalid:
        raise ConfigRejected(f"Invalid routing rule #{invalid[0]['id']} ({invalid[0]['type']})")
    return generate_config(
        active_node, all_nodes, rules, mode, settings_map, dns_rules, balancer_groups,
        routing_sets=routing_sets, device_set_macs=device_set_macs,
        active_circle_id=active_circle_id, active_circle_node_ids=active_circle_node_ids,
        mac_routes=await MacRouting.load(session, rules, device_set_macs, settings_map),
    )


async def _regenerate_and_write(session: AsyncSession, *, _self_heal_attempts: int = 0) -> None:
    from app.core.config_gen import write_config, ConfigRejected, _persist_validation_error
    from app.core.recovery import available

    try:
        config = await _build_config(session)
    except Exception as exc:
        hint = str(exc) if isinstance(exc, ConfigRejected) else "Cannot generate Xray configuration"
        await _persist_validation_error(hint)
        raise ConfigRejected(hint) from exc
    heal_target = await write_config(config, validate=True)

    # Strict shape check — `heal_target` should be either None or a
    # 2-tuple of (str, str). Anything else (e.g. a stray mock or a
    # future schema change) is treated as None to avoid running the
    # self-heal path on garbage. Pre-1.2.7 callers + tests using
    # `AsyncMock(write_config)` without `return_value=None` would
    # otherwise see a MagicMock here and attempt recursion.
    if not (
        isinstance(heal_target, tuple)
        and len(heal_target) == 2
        and isinstance(heal_target[0], str)
        and isinstance(heal_target[1], str)
    ):
        return

    if available():
        # A bad GeoData pair must not silently disable working policy.
        raise ConfigRejected("Missing GeoData category. Restore the verified pair.")
    if _self_heal_attempts >= 5:
        # Give up: keep the current `last_xray_validation_error` set so
        # the admin still sees the underlying problem; don't loop.
        logger.error(
            "Self-heal exhausted (5 attempts) — leaving last_xray_validation_error in place"
        )
        raise ConfigRejected("GeoData validation failed after retries")

    kind, tag = heal_target
    disabled_now = await _self_heal_disable_geo_rules(session, kind, tag)
    if not disabled_now:
        # No rules referenced the offending tag despite xray reporting
        # one — likely the rule was re-enabled or the parser disagrees
        # with xray. Stop trying to heal.
        logger.warning(
            "Self-heal: xray rejected %s:%s but no enabled rule references it; "
            "leaving config + error untouched", kind, tag,
        )
        raise ConfigRejected("Missing GeoData category")

    logger.info(
        "Self-heal disabled %d rule(s) referencing %s:%s — retrying config write (attempt %d)",
        len(disabled_now), kind, tag, _self_heal_attempts + 1,
    )
    await _regenerate_and_write(session, _self_heal_attempts=_self_heal_attempts + 1)


async def _self_heal_disable_geo_rules(
    session: AsyncSession, kind: str, tag: str
) -> List[int]:
    """Disable every enabled `RoutingRule` that references the given
    geosite/geoip tag, and append a record to the
    `Settings.auto_disabled_rules` JSON list. Returns the list of
    rule ids actually flipped.
    """
    from app.models import RoutingRule
    import json as _json
    from datetime import datetime as _dt, timezone as _tz

    rules = (await session.exec(
        select(RoutingRule).where(RoutingRule.enabled == True)
    )).all()

    affected: List[RoutingRule] = []
    needle_lc = tag.lower()
    for r in rules:
        rt = (r.rule_type or "").lower()
        mv = (r.match_value or "").lower()
        if rt == kind:
            parts = [p.strip() for p in mv.split(",") if p.strip()]
            if needle_lc in parts:
                affected.append(r)
        elif rt == "domain":
            # Inline `geosite:X` / `geoip:X` inside a domain-mode rule.
            inline = f"{kind}:{needle_lc}"
            parts = [p.strip() for p in mv.split(",") if p.strip()]
            if inline in parts:
                affected.append(r)

    if not affected:
        return []

    # Snapshot every attribute we'll need after commit() into plain
    # tuples — `session.commit()` expires SQLModel instance attrs by
    # default, and any subsequent attribute access triggers a lazy
    # reload that fails outside an awaitable context with
    # `MissingGreenlet` ("can't call await_only() here"). The
    # snapshot lets us read the values back without re-touching the
    # ORM after commit.
    snapshots = [
        (r.id, r.name, r.rule_type, r.match_value)
        for r in affected
    ]

    for r in affected:
        r.enabled = False
        session.add(r)

    # Append (rule_id, name, kind, tag, disabled_at) entries to the
    # settings key so the UI banner can show what happened. The list
    # acts as an inbox the admin clears explicitly via the banner's
    # "Re-enable" / "Delete" / "Dismiss" actions.
    row = (await session.exec(
        select(DBSettings).where(DBSettings.key == "auto_disabled_rules")
    )).first()
    try:
        existing = _json.loads(row.value) if row and row.value else []
        if not isinstance(existing, list):
            existing = []
    except Exception:
        existing = []

    now_iso = _dt.now(_tz.utc).isoformat(timespec="seconds")
    for rule_id, rule_name, rule_type, match_value in snapshots:
        existing.append({
            "rule_id": rule_id,
            "name": rule_name,
            "rule_type": rule_type,
            "match_value": match_value,
            "missing_kind": kind,
            "missing_tag": tag,
            "disabled_at": now_iso,
        })

    payload = _json.dumps(existing)
    if row:
        row.value = payload
        session.add(row)
    else:
        session.add(DBSettings(key="auto_disabled_rules", value=payload))

    await session.commit()
    # IDs returned from the pre-commit snapshot — `affected[i].id`
    # would re-fetch from the DB after the expire-on-commit.
    return [s[0] for s in snapshots]


async def _load_settings_map(session: AsyncSession) -> dict:
    rows = (await session.exec(select(DBSettings))).all()
    return {row.key: row.value for row in rows}


def _collect_bypass_dsts(rules: List[RoutingRule]) -> List[str]:
    cidrs = []
    for rule in rules:
        if rule.rule_type == "dst_ip" and rule.action == "direct" and rule.routing_set_id is None:
            cidrs.extend(v.strip() for v in rule.match_value.split(","))
    return cidrs


async def _resolve_hosts_to_cidrs(hosts: List[str], what: str) -> List[str]:
    """A-record IPs of `hosts` as /32 CIDRs, deduped in order. Resolution runs
    off the event loop with a 2 s budget per host; failures are skipped."""
    import asyncio
    import socket as _sock

    out: List[str] = []

    def _resolve_one(host: str) -> List[str]:
        try:
            infos = _sock.getaddrinfo(host, None, _sock.AF_INET, _sock.SOCK_STREAM)
        except Exception:
            return []
        results: List[str] = []
        for fam, _, _, _, sa in infos:
            if fam == _sock.AF_INET and sa and sa[0]:
                results.append(f"{sa[0]}/32")
        return results

    for raw in hosts:
        host = (raw or "").strip()
        if not host:
            continue
        try:
            cidrs = await asyncio.wait_for(
                asyncio.to_thread(_resolve_one, host),
                timeout=2.0,
            )
        except asyncio.TimeoutError:
            # Logged per call; a broken resolver shouldn't block reload pipelines.
            logger.warning(
                "%s: DNS resolution of %r timed out — skipping. "
                "Check /etc/resolv.conf if this persists.",
                what, host,
            )
            continue
        out.extend(cidrs)

    seen = set()
    uniq = []
    for c in out:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


async def _collect_panel_bypass_dsts(session: AsyncSession, settings_map: dict) -> List[str]:
    """IPs of every registered x-ui panel host, but only when the
    `xui_panel_bypass` setting is on (default off). Keeps the backend's own
    panel API calls off the tunnel, so they work while the active node is down."""
    if settings_map.get("xui_panel_bypass", "false").lower() != "true":
        return []
    from app.models import XuiServer, Server
    hosts = list((await session.exec(
        select(Server.host).join(XuiServer, XuiServer.server_id == Server.id)
    )).all())
    return await _resolve_hosts_to_cidrs(hosts, "panel bypass")


async def refresh_device_filters(session: AsyncSession, *, mode_changed: bool = False) -> None:
    """Include/exclude policies only affect nftables. Keep active Xray sessions alive."""
    from app.core.xray import xray_manager
    if not xray_manager.is_running:
        return
    settings_map = await _load_settings_map(session)
    if settings_map.get("mode") == "bypass" or settings_map.get("inbound_mode") == "tun":
        return
    if mode_changed or settings_map.get("device_routing_mode", "all") != "all":
        try:
            await _apply_nftables(session, settings_map)
        except Exception as exc:
            logger.exception("Could not apply device policies")
            raise HTTPException(503, "Device settings saved. Reload the proxy to retry applying them.") from exc


async def refresh_panel_bypass(session: AsyncSession) -> None:
    """Re-apply nftables after a panel was added/removed, when the bypass is on."""
    try:
        settings_map = await _load_settings_map(session)
        if settings_map.get("xui_panel_bypass", "false").lower() != "true":
            return
        from app.core.xray import xray_manager
        if xray_manager.is_running:
            await _apply_nftables(session, settings_map)
    except Exception as exc:
        logger.warning("Failed to refresh panel bypass: %s", exc)


async def _collect_naive_bypass_dsts(session: AsyncSession) -> List[str]:
    """
    Resolve IPs of all enabled naive upstream servers → /32 CIDRs.
    Used to prevent the tproxy output-chain loop for the sidecar's socket.
    Domain names are resolved via ``socket.getaddrinfo`` (A records only).

    Resolution runs OFF the event loop thread (``asyncio.to_thread``)
    and with a 2-second per-host budget. Resolving inline wedges the
    whole event loop when /etc/resolv.conf is misconfigured: glibc
    retries against zero nameservers and every endpoint touching
    ``_auto_reload_xray`` stalls with it.

    DNS-broken or host-unreachable cases are absorbed silently
    (worst case: loop prevention doesn't apply until the host
    resolves again — non-fatal).
    """
    import asyncio
    import socket as _sock

    nodes = list((await session.exec(
        select(Node).where(Node.protocol == "naive", Node.enabled == True)  # noqa: E712
    )).all())
    return await _resolve_hosts_to_cidrs([n.address for n in nodes], "naive bypass")


# ── Updates ───────────────────────────────────────────────────────────────────
#
# Checking happens here; applying does not. The update replaces this very
# container, so whatever process runs it dies partway through — the
# backend can only *request* an update and report the agent's progress.
# See `core/updater.py` for the full rationale.

@router.get("/update/check", response_model=UpdateCheckResult)
async def check_update(
    prerelease: bool = False, session: AsyncSession = Depends(get_session),
):
    """Ask GitHub for the newest release. Advisory — applies nothing."""
    from app.core.updater import check_for_update

    from app.core.updater import remember_check

    settings_map = await _load_settings_map(session)
    result = await check_for_update(settings_map, prerelease=prerelease)
    if not prerelease:
        remember_check(result)
    return result


@router.get("/update/available")
async def update_available():
    """Result of the daily background check (no network call): drives the
    header badge."""
    from app.core.updater import cached_check

    return cached_check()


@router.get("/update/status", response_model=UpdateStatus)
async def update_status():
    """Progress of an in-flight update.

    Read from the agent's status file, which is why it still answers
    correctly right after the backend was restarted by the update itself.
    """
    from app.core.updater import read_status, request_pending

    return UpdateStatus(**_status_with_queue())


def _status_with_queue() -> dict:
    """The agent's status, except that a request nobody has picked up yet
    reads as `queued`. Without this the file still holds the PREVIOUS run's
    terminal state (done/failed) until the agent starts, so the UI saw "idle",
    stopped polling and offered the button again."""
    from app.core.updater import read_status, request_pending

    data = dict(read_status())
    data["request_pending"] = request_pending()
    if data["request_pending"] and data.get("state") not in ("queued", "running"):
        data.update(state="queued", pct=0, step="queued", ok=None,
                    message="Waiting for the host update agent")
    return data


@router.post("/update/start", status_code=202, response_model=UpdateStatus)
async def start_update(body: UpdateStartRequest):
    """Hand an update to the host agent.

    202, not 200: the work happens outside this process and outlives the
    response. Poll `/update/status` for progress.
    """
    from app.core.updater import read_status, request_pending, write_request

    current = read_status()
    if current.get("state") in ("queued", "running") or request_pending():
        raise HTTPException(
            status_code=409,
            detail={
                "error": "an update is already in progress",
                "hint": "Wait for the running update to finish before starting another.",
            },
        )

    try:
        write_request(
            version=body.version, force=body.force, prerelease=body.prerelease,
        )
    except OSError as exc:
        # The data dir is a bind mount; if it is read-only the agent
        # could never see the request anyway. Say so plainly.
        raise HTTPException(
            status_code=500,
            detail=f"Could not queue the update request: {exc}",
        )

    return UpdateStatus(**_status_with_queue())
