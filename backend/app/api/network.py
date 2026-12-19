"""Network configuration API (v1.3.3).

Endpoints for the Settings → Network page.

Read paths:
    GET  /api/network/state           — current snapshot
    GET  /api/network/backups         — list of saved rollback points
    GET  /api/network/probe?ip=...    — pre-apply reachability check

Mutation paths (gateway / DNS only — see core/network_apply for the
scope rationale):
    POST /api/network/apply           — backup + apply gateway/DNS
    POST /api/network/rollback        — restore a backup (default: most recent)

Auth: every endpoint inherits the global auth dependency wired in
main.py via ``app.include_router(network.router, dependencies=_auth)``.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import logging
import time
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.database import get_session
from fastapi import Depends
from app.core import network_config, lan_change
from app.core import network_apply

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/network", tags=["network"])


# ── Schemas ────────────────────────────────────────────────────────────────

class ApplyBody(BaseModel):
    # Both optional — empty body is rejected in core.apply (no-op
    # surfaces as a 400 with a useful message). Mixing the two is
    # the common case: "set gateway to X, leave DNS alone".
    gateway: Optional[str] = Field(default=None, description="New default-route gateway IPv4")
    dns: Optional[List[str]] = Field(default=None, description="New DNS server list (replaces existing)")


class RollbackBody(BaseModel):
    # Empty = roll back the most recent backup.
    backup_id: Optional[str] = Field(default=None, description="Specific backup id; defaults to newest")


# ── Endpoints ──────────────────────────────────────────────────────────────

@router.get("/state")
def get_network_state() -> dict:
    """Current host network configuration snapshot.

    Pure read, ~50ms. Safe to poll from the UI.
    """
    state = network_config.read_state()
    logger.debug(
        "network state: iface=%r manager=%r mode=%r gw=%r warnings=%d",
        state.interface, state.manager, state.mode, state.gateway,
        len(state.warnings),
    )
    return state.to_dict()


@router.get("/interfaces")
def get_interfaces(setup: bool = False) -> dict:
    """Physical NICs plus whether this box could act as a full router.

    `router_capable` is the gate the UI uses: router mode needs a WAN and a
    LAN, so it is only offered on hardware with two or more real NICs.
    Virtual/container/tunnel interfaces are filtered out, so the count means
    what it says.
    """
    ifaces = network_config.list_interfaces()
    # Cards on the bus that produced no interface. Reporting an absence when
    # the hardware is physically present sends people looking anywhere but at
    # the driver — a purged firmware package cost an evening here.
    try:
        unclaimed = network_config.unclaimed_network_devices()
    except Exception:  # noqa: BLE001 — an extra hint must never break the list
        unclaimed = []
    result = {
        "items": ifaces,
        "count": len(ifaces),
        "router_capable": len(ifaces) >= 2,
        "unclaimed": unclaimed,
    }
    if setup:
        # Only the wizard needs the full scan. Keep the four-second link poll cheap.
        from app.core.network_setup import setup_inventory
        result["setup"] = setup_inventory()
    return result


class WifiSurvey(BaseModel):
    ports: list[str] = Field(min_length=1, max_length=2)
    wan: str = ""
    analyze: bool = False
    scan: bool = False


_survey_lock = asyncio.Lock()
_next_scan = 0.0


@asynccontextmanager
async def _scan_guard(scan: bool):
    # Opening Router also starts link diagnostics. Reading PHY capabilities
    # and counters is safe in parallel. Only off-channel scans need exclusion.
    if not scan:
        yield
        return
    from app.core import ipv6
    if _survey_lock.locked():
        raise HTTPException(409, "Wi-Fi scan in progress")
    async with _survey_lock:
        try:
            await asyncio.wait_for(ipv6.network_lock.acquire(), timeout=8)
        except asyncio.TimeoutError:
            raise HTTPException(409, "Network operation in progress") from None
        try:
            yield
        finally:
            ipv6.network_lock.release()


@router.post("/wifi/survey")
async def survey_wifi(body: WifiSurvey, session=Depends(get_session)):
    from app.core import wifi_analysis, router_mode
    global _next_scan
    async with _scan_guard(body.scan):
        settings = await router_mode._settings_map(session)
        wan = settings.get("wan_interface", "")
        items = await asyncio.to_thread(network_config.list_interfaces)
        candidates = {i["name"]: i for i in items if i.get("wireless") and not i.get("is_default_route")}
        if (len(set(body.ports)) != len(body.ports)
                or not set(body.ports) <= candidates.keys() - {wan, body.wan}):
            raise HTTPException(400, "Select LAN wireless adapters")
        # Preserve the selected band order, but use only inventory names for sysfs and iw.
        ports = [candidates[name]["name"] for name in body.ports]
        for item in items:
            uplink = item["name"]
            if uplink not in (wan, body.wan):
                continue
            phy = network_config._phy_for(uplink)
            if phy and any(network_config._phy_for(port) == phy for port in ports):
                raise HTTPException(400, "WAN and LAN share the same radio")
        if body.scan:
            if (not body.analyze or settings.get("operating_mode") != "router"
                    or not set(ports) <= set(router_mode._lan_members(settings))
                    or settings.get("router_mode_confirm_deadline") or lan_change.pending()):
                raise HTTPException(409, "Confirm the LAN configuration before scanning")
            if time.monotonic() < _next_scan:
                raise HTTPException(429, "Wait a minute between Wi-Fi scans")
            _next_scan = time.monotonic() + 60
        return await asyncio.to_thread(wifi_analysis.inspect, ports, wan,
                                       analyze=body.analyze, scan=body.scan)


@router.get("/router-mode")
async def router_mode_status(session=Depends(get_session)) -> dict:
    """Configured mode plus what the dataplane is actually running."""
    from app.core import router_mode
    return await router_mode.status(session)


@router.post("/router-mode/confirm")
async def confirm_router_mode(session=Depends(get_session)) -> dict:
    """Tell the watchdog the network still works, cancelling the auto-revert.

    Deliberately a separate action rather than something the apply implies:
    the point is that a human confirms from a machine that can still reach the
    panel. An apply that confirms itself proves nothing.
    """
    from app.core import router_watchdog
    async with lan_change.lock:
        ok = await router_watchdog.confirm(session)
    return {"confirmed": ok}


@router.get("/router-mode/pending")
async def router_mode_pending(session=Depends(get_session)) -> dict:
    """Seconds remaining before an unconfirmed apply is rolled back."""
    from app.core import router_watchdog
    from datetime import datetime, timezone
    trial = lan_change.pending()
    if trial:
        return {"pending": True, "seconds_left": trial["seconds_left"], "lan": trial}
    deadline = await router_watchdog.pending(session)
    if deadline is None:
        return {"pending": False, "seconds_left": 0}
    left = (deadline - datetime.now(timezone.utc)).total_seconds()
    return {
        "pending": True,
        "deadline": deadline.isoformat(),
        "wifi": await router_watchdog.wifi_pending(session),
        "seconds_left": max(0, int(left)),
    }


class LanPreview(BaseModel):
    address: str = Field(min_length=7, max_length=18)


class LanApply(LanPreview):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class LanDecision(BaseModel):
    trial_id: str = Field(pattern=r"^[0-9a-f]{32}$")


async def _lan_result(operation):
    try:
        return await operation
    except lan_change.LanError as exc:
        raise HTTPException(409, {"code": exc.args[0], "context": list(exc.args[1:])}) from exc
    except Exception as exc:
        logger.error("LAN operation failed: %s", type(exc).__name__)
        raise HTTPException(503, {"code": "operation_failed"}) from exc


@router.get("/lan")
async def lan_status(session=Depends(get_session)):
    return await _lan_result(lan_change.preview(session))


@router.post("/lan/preview")
async def preview_lan(body: LanPreview, session=Depends(get_session)):
    return await _lan_result(lan_change.preview(session, body.address))


@router.post("/lan/apply")
async def apply_lan(body: LanApply, session=Depends(get_session)):
    return await _lan_result(lan_change.preview(session, body.address, body.revision))


@router.post("/lan/confirm", status_code=204)
async def confirm_lan(body: LanDecision, session=Depends(get_session)):
    await _lan_result(lan_change.resolve(session, body.trial_id, keep=True))


@router.post("/lan/rollback", status_code=204)
async def rollback_lan(body: LanDecision, session=Depends(get_session)):
    await _lan_result(lan_change.resolve(session, body.trial_id, keep=False))


@router.get("/router-mode/diagnose")
async def router_mode_diagnose(session=Depends(get_session)) -> dict:
    """Read the WAN counters and explain them.

    Exists because the two rules the uplink depends on — DHCP replies and the
    ICMP that PMTU discovery needs — fail silently. Without this the operator
    is left with "the internet is broken" and no way to tell which.

    The configured WAN port is passed through so the findings can look at what
    it actually holds: a counter at zero means something different on a port
    that already has an address than on one that has none.
    """
    from sqlmodel import select as _sel
    from app.models import Settings as _S
    from app.core import router_mode

    wan = ""
    try:
        # The interface traffic actually leaves by, not the port in the
        # settings: PPPoE moves it to a ppp link and a VLAN tag renames it,
        # and every rule and counter the findings read is attached to that.
        rows = (await session.exec(_sel(_S))).all()
        wan = router_mode.effective_wan({r.key: r.value for r in rows})
    except Exception:  # noqa: BLE001 — diagnosis degrades, it doesn't fail
        wan = ""
    return {"findings": await router_mode.diagnose_wan(wan)}


@router.get("/backups")
def get_backups() -> dict:
    """List saved rollback points, newest first."""
    items = network_apply.list_backups()
    return {"items": items, "count": len(items)}


@router.delete("/backups/{backup_id}")
def delete_backup(backup_id: str) -> dict:
    """Delete one backup. Idempotent — gone-already is treated as ok."""
    try:
        network_apply.delete_backup(backup_id)
    except network_apply.NetworkApplyError as e:
        raise HTTPException(400, detail=str(e))
    return {"ok": True, "id": backup_id}


@router.delete("/backups")
def clear_backups() -> dict:
    """Wipe every backup. UI confirms first."""
    try:
        removed = network_apply.delete_all_backups()
    except network_apply.NetworkApplyError as e:
        raise HTTPException(400, detail=str(e))
    return {"ok": True, "removed": removed}


@router.get("/probe")
def probe(ip: str = Query(..., description="Candidate gateway IPv4 address")) -> dict:
    """Quick reachability check on a candidate gateway.

    Frontend uses this BEFORE submitting an apply — refusing to even
    attempt the change if the new gateway can't be pinged saves the
    operator from a bad reapply that leaves them without internet.
    """
    try:
        return network_apply.probe_gateway(ip)
    except network_apply.NetworkApplyError as e:
        raise HTTPException(400, detail=str(e))


async def _refuse_in_router_mode(session) -> None:
    """Block host-network edits while PiTun is the router.

    These endpoints rewrite the default route and the manager's persistent
    config. In gateway mode that only affects the box itself. In router mode
    the box IS the route for every LAN client, so one click from a Settings
    tab left open since before the switch takes the whole network off the
    internet — and the change survives a reboot. Router mode owns the uplink
    through its own WAN settings; there is no reason for both paths to be live.
    """
    from sqlmodel import select as _sel
    from app.models import Settings as _S
    row = (await session.exec(_sel(_S).where(_S.key == "operating_mode"))).first()
    if row and row.value == "router":
        raise HTTPException(
            409,
            "This box is running as a router, so its uplink is managed under "
            "Settings → Network → Internet connection. Changing the host route "
            "here would cut every LAN client off. Switch back to gateway mode "
            "first if you really need this.",
        )


@router.post("/apply")
async def apply_changes(body: ApplyBody, session=Depends(get_session)) -> dict:
    """Apply gateway and/or DNS changes.

    Captures a backup of the current config FIRST so /rollback can
    return to this state at any time. Apply itself uses ``ip route
    replace`` + /etc/resolv.conf rewrite for immediate effect, plus
    edits the persistent manager config (interfaces / nmconnection)
    so the change survives reboot.
    """
    await _refuse_in_router_mode(session)
    try:
        backup = network_apply.apply(
            network_apply.ApplyRequest(gateway=body.gateway, dns=body.dns),
        )
    except network_apply.NetworkApplyError as e:
        raise HTTPException(400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger.exception("network apply failed unexpectedly")
        raise HTTPException(500, detail=f"Internal error during apply: {e}")

    new_state = network_config.read_state()
    return {
        "ok": True,
        "backup": {
            "id": backup.id,
            "created_at": backup.created_at,
            "manager": backup.manager,
            "live_state": backup.live_state,
        },
        "new_state": new_state.to_dict(),
    }


@router.post("/rollback")
async def rollback(
    body: Optional[RollbackBody] = None, session=Depends(get_session),
) -> dict:
    """Restore a backup.

    Default (no body or empty backup_id) → newest backup. Explicit
    id rolls back to that specific snapshot — useful for going
    further back than the immediately preceding state.

    `body` is Optional at the FastAPI signature level too — `POST`
    with no body was returning 422 ("Field required") until v1.3.5
    even though the docstring promised it would work. The "Rollback"
    button in the UI sends a body-less POST, so this 422 was a real
    UX paper cut.
    """
    await _refuse_in_router_mode(session)
    backup_id = body.backup_id if body is not None else None
    try:
        backup = network_apply.rollback(backup_id)
    except network_apply.NetworkApplyError as e:
        raise HTTPException(400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger.exception("network rollback failed unexpectedly")
        raise HTTPException(500, detail=f"Internal error during rollback: {e}")

    new_state = network_config.read_state()
    return {
        "ok": True,
        "restored_from": {
            "id": backup.id,
            "created_at": backup.created_at,
            "live_state": backup.live_state,
        },
        "new_state": new_state.to_dict(),
    }
