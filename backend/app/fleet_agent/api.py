import asyncio
import json
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from sqlmodel.ext.asyncio.session import AsyncSession
from app.database import get_async_engine
from pydantic import BaseModel, StringConstraints
from pydantic import SecretStr
import httpx
from .relay_setup import router as relay_router
from .trust import pin_ca, trust_context
from .managed_box import connect_box
from . import local_dns
from .groups import add_controller, group_directories, membership
from .registration import register
from .browsers import router as browser_router

from app.fleet_agent.identity import DeviceIdentity

router = APIRouter(prefix="/fleet", tags=["fleet"])
router.include_router(browser_router)
router.include_router(relay_router)


@router.post("/enable")
async def enable(request: Request):
    from .transport import run
    if not request.app.state.fleet_enabled:
        root = Path("data/fleet")
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        (root / "enabled").touch(mode=0o600)
        request.app.state.fleet_enabled = True
        request.app.state.fleet_task = asyncio.create_task(run())
    return {"enabled": True}


@router.get("/status")
async def status(request: Request):
    zones = {}
    if request.app.state.fleet_enabled:
        async with AsyncSession(get_async_engine()) as session:
            _, zones = await local_dns.registry(session)

    def summary(origin, directory):
        profile = directory / "profile.json"
        info = json.loads(profile.read_text()) if profile.is_file() else {}
        return {"controller": origin, "enrolled": (directory / "registration.json").is_file(),
                "managed": (directory / "group.crt").is_file(),
                "device_id": info.get("device_id"), "wg_port": info.get("wg_port"),
                "dns_zone": zones.get(origin, {}).get("zone"),
                "panel_url": f"https://{info['panel_name']}:{info['panel_port']}/" if info else None}
    return {"enabled": request.app.state.fleet_enabled, "enrolled": Path("data/fleet/registration.json").is_file(),
            "groups": [summary(origin, directory)
                       for origin, directory in group_directories().items()] if request.app.state.fleet_enabled else []}


class ControllerOrigin(BaseModel):
    origin: Annotated[str, StringConstraints(min_length=8, max_length=255)]


@router.post("/controllers", status_code=201)
async def configure_controller(body: ControllerOrigin, request: Request):
    if not request.app.state.fleet_enabled:
        raise HTTPException(409, "Fleet disabled")
    try:
        origin = await asyncio.to_thread(add_controller, body.origin)
    except ValueError:
        raise HTTPException(422, "Enter an HTTPS origin without a path or credentials") from None
    return {"controller": origin}


class EnrollmentSubject(BaseModel):
    controller: str | None = None
    device_id: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]


@router.post("/enrollment/request")
async def prepare_enrollment(subject: EnrollmentSubject, request: Request) -> dict[str, str]:
    if not request.app.state.fleet_enabled:
        raise HTTPException(409, "Fleet is disabled")
    try:
        directory = membership(subject.controller)[1] if subject.controller or group_directories() else Path("data/fleet")
    except ValueError:
        raise HTTPException(409, "Unknown group controller") from None
    identity = await asyncio.to_thread(DeviceIdentity.load_or_create, directory)
    return identity.enrollment_request(subject.device_id)


class EnrollmentImport(EnrollmentSubject):
    controller: str
    enrollment_id: str
    enrollment_token: SecretStr
    controller_ca: Annotated[str, StringConstraints(max_length=8192)] | None = None
    panel_zone: Annotated[str, StringConstraints(max_length=187)] | None = None


@router.post("/enrollment/complete")
async def complete_enrollment(body: EnrollmentImport, request: Request, background_tasks: BackgroundTasks):
    if not request.app.state.fleet_enabled:
        raise HTTPException(409, "Fleet is disabled")
    try:
        origin, directory = membership(body.controller)
    except ValueError:
        raise HTTPException(409, "Invitation does not match the configured controller")
    try:
        if body.controller_ca:
            if body.panel_zone:
                await local_dns.preflight(origin, body.panel_zone)
            if (directory / "registration.json").exists() and not (directory / "group.crt").exists():
                raise HTTPException(409, "Existing group uses system trust")
            pin_ca(directory, body.controller_ca)
        async with httpx.AsyncClient(verify=trust_context(directory), trust_env=False, timeout=15) as client:
            await register(directory, origin, body.device_id, body.enrollment_id,
                           body.enrollment_token.get_secret_value(), client)
    except local_dns.ZoneConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except httpx.HTTPStatusError as exc:
        raise HTTPException(409 if exc.response.status_code < 500 else 502, "Controller declined enrollment") from None
    except (httpx.RequestError, ValueError, KeyError, OSError):
        raise HTTPException(502, "Could not complete device registration") from None
    if body.controller_ca:
        await connect_managed(origin, background_tasks, body.panel_zone)
        return {"enrolled": True, "connected": True}
    return {"enrolled": True}


@router.post("/connection")
async def connect(body: ControllerOrigin, request: Request, background_tasks: BackgroundTasks):
    if not request.app.state.fleet_enabled:
        raise HTTPException(409, "Fleet disabled")
    await connect_managed(body.origin, background_tasks)
    return {"connected": True}


async def connect_managed(origin, background_tasks, expected_zone=None):
    try:
        await connect_box(origin, background_tasks, expected_zone)
    except local_dns.ZoneConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception:
        raise HTTPException(502, "Could not start the group agent. Check controller, Docker and relay connectivity") from None


@router.get("/panel-ca")
async def panel_ca(group: str, request: Request):
    if not request.app.state.fleet_enabled:
        raise HTTPException(409, "Fleet disabled")
    try:
        _, directory = membership(group)
        return {"pem": (directory / "panel/ca.crt").read_text()}
    except (ValueError, OSError):
        raise HTTPException(404, "Panel CA unavailable") from None
