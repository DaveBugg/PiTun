"""Manage the fixed-destination Group relay over host-key-pinned SSH."""
import asyncio
import hashlib
import os
import tempfile
from ipaddress import IPv4Address
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

import asyncssh
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlmodel.ext.asyncio.session import AsyncSession

from .deployment import DeployGroup, deploy
from app.fleet_common.wireguard import address, key
from app.core.jobs import SlotBusy, job_manager
from app.database import get_session
from app.models import Server

router = APIRouter(prefix="/relays")
HOST_SCRIPT = Path(__file__).with_name("prepare_relay.sh")


class HostTrust(BaseModel):
    host: str
    port: int
    fingerprint: Annotated[str, Field(pattern=r"^SHA256:[A-Za-z0-9+/]{43}$")]


def pin_file(server):
    endpoint = f"{server.host.lower()}:{server.port}".encode()
    return Path("data/fleet/ssh-hosts") / hashlib.sha256(endpoint).hexdigest()


def saved_pin(server):
    try:
        return pin_file(server).read_text(encoding="ascii")
    except FileNotFoundError:
        return None


def remember(server, fingerprint):
    path = pin_file(server)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(fingerprint.encode("ascii"))
    try:
        try:
            os.link(temp.name, path)
        except FileExistsError:
            if saved_pin(server) != fingerprint:
                raise HTTPException(409, "SSH host key changed")
    finally:
        Path(temp.name).unlink(missing_ok=True)


async def relay_server(sid: int, request: Request, db: AsyncSession = Depends(get_session)):
    if not request.app.state.fleet_enabled:
        raise HTTPException(409, "Group disabled")
    server = await db.get(Server, sid)
    if not server:
        raise HTTPException(404, "Unknown saved server")
    return server


@router.get("/{sid}/host-key")
async def host_key(server=Depends(relay_server)):
    try:
        public = await asyncio.wait_for(asyncssh.get_server_host_key(server.host, server.port, config=None), 12)
    except (asyncssh.Error, OSError, asyncio.TimeoutError):
        raise HTTPException(502, "Could not read the SSH host key") from None
    if public is None:
        raise HTTPException(502, "Server did not present an SSH host key")
    fingerprint = public.get_fingerprint("sha256")
    stored = saved_pin(server)
    return {"host": server.host, "port": server.port, "fingerprint": fingerprint, "algorithm": public.get_algorithm(),
            "status": "new" if stored is None else "trusted" if stored == fingerprint else "changed"}


@router.post("/{sid}/host-key")
async def confirm_host_key(body: HostTrust, server=Depends(relay_server)):
    if (server.host, server.port) != (body.host, body.port):
        raise HTTPException(409, "Server address changed")
    remember(server, body.fingerprint)
    return {"trusted": True}


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["inspect", "harden"]
    fingerprint: Annotated[str, Field(pattern=r"^SHA256:[A-Za-z0-9+/]{43}$")]
    enable_firewall: bool = False


class InstallHub(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["install-wireguard"]
    fingerprint: Annotated[str, Field(pattern=r"^SHA256:[A-Za-z0-9+/]{43}$")]
    hub: IPv4Address
    port: Annotated[int, Field(ge=1024, le=65535)]


@asynccontextmanager
async def connection(server, pin):
    class Pinned(asyncssh.SSHClient):
        def validate_host_public_key(self, host, addr, port, key):
            return key.get_fingerprint("sha256") == pin

    # An explicit empty trust set always delegates validation to the pin callback.
    options = dict(host=server.host, port=server.port, username=server.user, known_hosts=((), (), ()),
                   config=None, client_factory=Pinned, agent_path=None, connect_timeout=12, encoding=None)
    if server.auth_type == "key":
        options["client_keys"] = [asyncssh.import_private_key(server.private_key, server.passphrase or None)]
    else:
        options.update(password=server.password, client_keys=[])
    async with asyncssh.connect(**options) as ssh:
        yield ssh


async def run(ssh, cmd, data=None, timeout=600):
    result = await ssh.run(cmd, input=data, timeout=timeout)
    if result.exit_status != 0:
        # SSH and container output may contain environment values. Only propagate the exit status.
        raise RuntimeError(f"Remote step failed (exit {result.exit_status})")
    return result.stdout


async def execute(server, plan, log):
    if isinstance(plan, DeployGroup):
        async with connection(server, plan.fingerprint) as ssh:
            return await deploy(ssh, plan, server, log)
    if isinstance(plan, InstallHub):
        script = HOST_SCRIPT.with_name("install_hub.sh").read_text().encode()
        # A non-root saved SSH account must already have passwordless sudo.
        command = f"if [ $(id -u) = 0 ]; then bash -s -- {plan.port} {plan.hub}; else sudo -n bash -s -- {plan.port} {plan.hub}; fi"
        async with connection(server, plan.fingerprint) as ssh:
            result = await ssh.run(command, input=script, timeout=90)
        failures = {20: "Existing hub has different settings", 21: "WireGuard configuration already in use",
                    22: "UDP port is occupied", 23: "Hub address overlaps a host route",
                    24: "Enable UFW before installing a public relay", 26: "Existing hub is inactive"}
        if result.exit_status:
            raise RuntimeError(failures.get(result.exit_status, "Hub setup failed; check prerequisites and sudo"))
        public_key = key(result.stdout.decode().strip())
        await log("stdout", f"WireGuard listening on UDP {plan.port}. Hub public key: {public_key}")
        return {"port": plan.port, "hub": str(plan.hub), "public_key": public_key}
    command = f"bash -s -- {plan.action} {int(server.port)} " + ("enable" if plan.enable_firewall else "keep")
    async with connection(server, plan.fingerprint) as ssh:
        result = await run(ssh, command, HOST_SCRIPT.read_text().encode())
    if plan.action == "inspect":
        lines = result.decode(errors="replace").splitlines()
        if not lines or lines[0] not in ("PiTun group: free", "PiTun group: present"):
            raise RuntimeError("Unable to verify VPS group state")
        for line in lines[:110]:
            await log("stdout", line[:180])
        return {"action": plan.action, "group_state": lines[0].removeprefix("PiTun group: ")}
    return {"action": plan.action}


@router.post("/{sid}/jobs", status_code=202)
async def start(sid: int, plan: Plan | InstallHub | DeployGroup, server=Depends(relay_server), db: AsyncSession = Depends(get_session)):
    if saved_pin(server) != plan.fingerprint:
        raise HTTPException(409, "Confirm the SSH host key before connecting")
    if isinstance(plan, DeployGroup) and server.port in (plan.https_port, plan.panel_port):
        raise HTTPException(422, "Group TCP ports must differ from the saved SSH port")
    if isinstance(plan, InstallHub):
        try:
            address(str(plan.hub) + "/32")
        except ValueError:
            raise HTTPException(422, "Invalid WireGuard hub address") from None
    # Detach the snapshot before the request session closes.
    db.expunge(server)
    async def runner(_, log):
        try:
            return await execute(server, plan, log)
        except asyncssh.HostKeyNotVerifiable:
            raise RuntimeError("SSH host key changed. Connection stopped.") from None
        except (asyncssh.Error, OSError, asyncio.TimeoutError):
            raise RuntimeError("Connection failed; check SSH credentials, fingerprint and reachability") from None
    try:
        job = await job_manager.start_deploy(server_id=sid, server_name=server.name, protocol="fleet-relay",
                                           config=plan.model_dump(mode="json"), runner=runner, kind=plan.action)
    except SlotBusy:
        raise HTTPException(409, "Another relay operation is running") from None
    return {"job_id": job}
