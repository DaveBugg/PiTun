"""Authenticated management actions remain available when Xray is down."""
import asyncio
from contextlib import closing
import ipaddress
import json
from pathlib import Path
import re
import socket
import struct
from typing import Literal

import docker
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.auth import check_credentials
from app.api.system import _build_config, _load_settings_map
from app.core.auth import get_current_user, verify_password
from app.config import settings
from app.core import config_gen, recovery
from app.core.dataplane import apply_dataplane
from app.core.nftables import _run_exec
from app.core.xray import xray_manager
from app.database import get_session
from app.models import RoutingRule, Node, Settings, User

router = APIRouter(prefix="/recovery", tags=["recovery"])


class KeyDownload(BaseModel):
    password: SecretStr


def _panel_proxy(address: str) -> bool:
    """Only trust HTTPS attestation from our actual nginx container."""
    try:
        with closing(docker.from_env(timeout=3)) as client:
            networks = client.containers.get("pitun-nginx").attrs["NetworkSettings"]["Networks"]
        return any(address == net.get("IPAddress") for net in networks.values())
    except (docker.errors.DockerException, OSError, KeyError):
        return False


def _host_request(command: bytes) -> dict:
    # The backend uses the host network namespace. The key stays outside the
    # container filesystem, its volume mounts and all panel backup archives.
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as conn:
        conn.settimeout(8)
        conn.connect(b"\0pitun-recovery-v1")
        _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != 0:
            raise PermissionError("Untrusted host listener")
        conn.send(command)
        return json.loads(conn.recv(4096))


async def _host_info(*, download=False):
    try:
        reply = await asyncio.to_thread(_host_request, b"key" if download else b"addresses")
        addresses = [str(ipaddress.IPv4Address(ip)) for ip in reply["addresses"]]
        if not addresses:
            raise ValueError
        key = reply["key"] if download else ""
        if download and not re.fullmatch(r"[a-zA-Z0-9_-]{32,64}", key):
            raise ValueError
        return addresses, key
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        raise HTTPException(503, "Host Recovery unavailable") from None


@router.get("/host")
async def host_info(request: Request, response: Response, user: User = Depends(get_current_user)):
    response.headers["Cache-Control"] = "no-store"
    addresses, _ = await _host_info()
    factory = await asyncio.to_thread(verify_password, "password", user.password_hash)
    return {"addresses": addresses, "change_password": factory,
            "group": request.headers.get("x-pitun-group") == "1"}


async def _verify_owner(body: KeyDownload, request: Request, user: User, session: AsyncSession):
    if user.username != "admin" or request.headers.get("x-pitun-group") == "1":
        raise HTTPException(403, "Administrator required")
    if (request.headers.get("x-pitun-key-transport") != "https" or not request.client
            or not await asyncio.to_thread(_panel_proxy, request.client.host)):
        raise HTTPException(403, "Open Settings over HTTPS")
    password = body.password.get_secret_value()
    if not password or len(password.encode()) > 72:
        raise HTTPException(403, "Invalid password")
    await check_credentials(user, password, session, failure=403)
    if password == "password":
        raise HTTPException(409, "Change the factory password first")


class HomeChange(KeyDownload):
    address: ipaddress.IPv4Address | None


async def _home(command: bytes):
    try:
        result = await asyncio.to_thread(_host_request, command)
        if result.get("error") == "lan":
            raise HTTPException(409, "LAN changed")
        return {key: result[key] for key in ("options", "selected", "configured")}
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        raise HTTPException(503, "Host Recovery unavailable") from None


@router.get("/home")
async def home_info(request: Request, response: Response, user: User = Depends(get_current_user)):
    if user.username != "admin" or request.headers.get("x-pitun-group") == "1":
        raise HTTPException(403, "Administrator required")
    response.headers["Cache-Control"] = "no-store"
    return await _home(b"home")


@router.post("/home")
async def set_home(body: HomeChange, request: Request, user: User = Depends(get_current_user),
                   session: AsyncSession = Depends(get_session)):
    await _verify_owner(body, request, user, session)
    return await _home(b"home-off" if body.address is None else f"home-on:{body.address}".encode())


@router.post("/key")
async def download_key(body: KeyDownload, request: Request,
                       user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)):
    await _verify_owner(body, request, user, session)
    addresses, key = await _host_info(download=True)
    links = "\n".join(f"https://{ip}:911/" for ip in addresses)
    return Response(
        f"PiTun Recovery\n\n{links}\n\nRecovery key / Аварийный ключ\n{key}\n\n"
        "Keep this file private. Храните файл в безопасном месте.\n",
        media_type="text/plain",
        headers={"Content-Disposition": 'attachment; filename="PiTun-Recovery.txt"',
                 "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                 "Pragma": "no-cache"},
    )


class Action(BaseModel):
    action: Literal["check", "retry", "disable", "restore_geo", "restore"]
    rules: list[int] = Field(default_factory=list, max_length=500)


async def _invalid(session: AsyncSession) -> list:
    rules = (await session.exec(select(RoutingRule).where(RoutingRule.enabled == True))).all()
    return recovery.invalid_rules(rules)


async def _guard() -> bool | None:
    try:
        rc, output, _ = await asyncio.wait_for(
            _run_exec("nft", "list", "table", "inet", "pitun"), timeout=2)
        return rc == 0 and "guard_drops" in output
    except (OSError, asyncio.TimeoutError):
        return None


@router.get("")
async def status(request: Request, session: AsyncSession = Depends(get_session)):
    keys = ("active_node_id", "last_xray_validation_error", "kill_switch", "auto_restart_xray")
    rows = (await session.exec(select(Settings).where(Settings.key.in_(keys)))).all()
    opts = {row.key: row.value for row in rows}
    active = bool(opts.get("active_node_id"))
    running = xray_manager.is_running
    error = opts.get("last_xray_validation_error") or ""
    booting = request.app.state.network_booting
    failed = request.app.state.network_failed
    invalid = await _invalid(session) if error or not running else []
    enabled = opts.get("kill_switch", "false").lower() == "true"
    reason = "ok"
    if invalid:
        reason = "rules"
    elif error:
        reason = "geo" if "geo" in error.lower() or not recovery.has_geo_files() else "config"
    elif running and xray_manager.recovered:
        reason = "fallback"
    elif failed:
        reason = "network"
    elif not running and (active or xray_manager.wanted or xray_manager.user_stopped):
        if booting:
            reason = "boot"
        elif xray_manager.user_stopped or (not xray_manager.wanted and opts.get("auto_restart_xray") == "false"):
            reason = "stopped"
        else:
            reason = "down"
    return dict(reason=reason, running=running, booting=booting, backup=recovery.available(),
                fallback=xray_manager.recovered and running, invalid=invalid, kill_switch=enabled,
                guarded=await _guard() if enabled and not running else None)


@router.post("")
async def execute(body: Action, request: Request, session: AsyncSession = Depends(get_session)):
    lock = request.app.state.recovery_lock
    if lock.locked() or request.app.state.network_booting:
        raise HTTPException(409, "Network startup or recovery is in progress")
    async with lock:
        try:
            async with asyncio.timeout(90):
                await _execute(body, session)
        except (HTTPException, config_gen.ConfigRejected):
            raise
        except Exception as exc:
            if body.action != "check":
                request.app.state.network_failed = True
            raise HTTPException(503, "Recovery incomplete. Check the configuration and local backup.") from exc
        if body.action != "check":
            request.app.state.network_failed = False
        return {"ok": True, "running": xray_manager.is_running}


async def _execute(body: Action, session: AsyncSession):
    opts = await _load_settings_map(session)
    active = opts.get("active_node_id", "")
    node = await session.get(Node, int(active)) if active.isdecimal() else None
    if body.action != "check" and (not node or not node.enabled or opts.get("mode") == "bypass"):
        raise HTTPException(409, "Select an enabled node and a proxy mode first")
    skip = frozenset(body.rules) if body.action == "disable" else frozenset()
    if body.action == "disable":
        invalid = await _invalid(session)
        if not invalid or set(body.rules) != {r["id"] for r in invalid}:
            raise HTTPException(409, "Invalid rules changed. Refresh the report.")
    if body.action in ("restore", "restore_geo"):
        if not recovery.available():
            raise HTTPException(409, "No verified backup")
        await recovery.restore(session, geo_only=body.action == "restore_geo")
        return

    try:
        config = await _build_config(session, skip_rules=skip)
    except Exception as exc:
        hint = str(exc) if isinstance(exc, config_gen.ConfigRejected) else "Cannot generate Xray configuration"
        await config_gen._persist_validation_error(hint)
        raise config_gen.ConfigRejected(hint) from exc
    if not Path(settings.xray_binary).exists():
        raise HTTPException(503, "Xray is unavailable")
    target = await config_gen.write_config(config, check_only=body.action == "check")
    if target:
        raise config_gen.ConfigRejected("Xray rejected GeoData")
    if body.action != "check":
        if skip:
            for rule_id in skip:
                rule = await session.get(RoutingRule, rule_id)
                rule.enabled = False
                session.add(rule)
            await session.commit()
        await apply_dataplane("start")
        await recovery._confirm()
