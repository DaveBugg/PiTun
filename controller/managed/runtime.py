"""Management API and raw panel relay for a dedicated group network namespace."""
import asyncio
import base64
import logging
from contextlib import asynccontextmanager
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from fastapi import Depends, HTTPException, FastAPI
from sqlmodel import Session, select

from backend.app.fleet_common.wireguard import address, key
from controller.app.browser_access import BrowserCertificate, app as management, box_identity, peer
from controller.app.invitations import invitation_document
from controller.app.registration import RegisteredDevice, database, get_session, router
from controller.app.transport import transports, wg_panel

BOXES = Path("/run/pitun-group/boxes")


def peer_address(value):
    ip = address(value)
    hub = ipaddress.IPv4Interface(os.environ["FLEET_HUB"] + "/24")
    if ipaddress.IPv4Address(ip) not in hub.network.hosts() or ip == str(hub.ip):
        raise ValueError("Choose an unused box address in the hub /24")
    return ip


async def dial_panel(ip):
    return await wg_panel(ip, 8443)


def active_peers():
    with Session(database()) as db:
        return {box.device_id: (peer_address(box.wg_address), key(box.wg_public_key))
                for box in db.exec(select(RegisteredDevice).where(RegisteredDevice.revoked == False))
                if box.wg_address and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", box.device_id)}


async def command(*args):
    process = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE)
    output, _ = await process.communicate()
    if process.returncode:
        raise RuntimeError("Could not reconcile group WireGuard peers")
    return output.decode()


async def reconcile_once(listeners):
    desired = await asyncio.to_thread(active_peers)
    routes = {route["dst"].split("/")[0] for route in json.loads(
        await command("ip", "-j", "route", "show", "dev", "wg-fleet"))}
    interface = json.loads(await command("ip", "-j", "link", "show", "dev", "wg-fleet"))[0]
    enabled = "UP" in interface["flags"]
    wanted_keys = {public for _, public in desired.values()}
    current_keys = set((await command("wg", "show", "wg-fleet", "peers")).split())
    for removed in current_keys - wanted_keys:
        await command("wg", "set", "wg-fleet", "peer", removed, "remove")
    for name in list(listeners):
        if name in desired and listeners[name][1:] == desired[name]:
            continue
        server, ip, public = listeners.pop(name)
        server.close()
        await server.wait_closed()
        (BOXES / name).unlink(missing_ok=True)
        if ip in routes:
            await command("ip", "route", "del", ip + "/32", "dev", "wg-fleet")
            routes.discard(ip)
    for name, (ip, public) in desired.items():
        if enabled and ip not in routes:
            await command("ip", "route", "replace", ip + "/32", "dev", "wg-fleet")
        if name in listeners:
            continue
        await command("wg", "set", "wg-fleet", "peer", public, "allowed-ips", ip + "/32")
        async def incoming(reader, writer, device=name, dest=ip):
            try:
                await transports.relay(device, dest + "/32", reader, writer, dial=dial_panel)
            finally:
                writer.close()
        path = BOXES / name
        path.unlink(missing_ok=True)
        server = await asyncio.start_unix_server(incoming, path=path)
        path.chmod(0o666)
        listeners[name] = server, ip, public


async def reconcile():
    listeners = {}
    try:
        while True:
            try:
                await reconcile_once(listeners)
            except Exception:
                logging.getLogger(__name__).exception("Could not reconcile group routes")
            await asyncio.sleep(2)
    finally:
        for server, _, _ in listeners.values():
            server.close()
            await server.wait_closed()


@asynccontextmanager
async def lifespan(_):
    task = asyncio.create_task(reconcile())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await transports.close()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.include_router(management.router)
app.include_router(router)


@app.get("/agent/profile")
def profile(cert=Depends(peer), db: Session = Depends(get_session)):
    device, ip = box_identity(cert, db.get_bind())
    return {"device_id": device, "address": peer_address(ip), "hub": os.environ["FLEET_HUB"],
            "hub_key": subprocess.check_output(["wg", "show", "wg-fleet", "public-key"], text=True).strip(),
            "wg_port": int(os.environ["FLEET_WG_PORT"]), "panel_port": int(os.environ["FLEET_PANEL_PORT"]),
            "panel_name": device + "." + os.environ["FLEET_ZONE"]}


@app.get("/agent/browser/{fingerprint}")
def authorize_browser(fingerprint: str, cert=Depends(peer), db: Session = Depends(get_session)):
    device, _ = box_identity(cert, db.get_bind())
    row = db.exec(select(BrowserCertificate).where(BrowserCertificate.fingerprint == fingerprint)).first()
    if not row or row.revoked or device not in row.devices:
        raise HTTPException(403, "Browser access denied")
    return {"allowed": True}


def bootstrap():
    public = json.loads(Path("/state/owner.json").read_text())
    with Session(database()) as db:
        box = db.get(RegisteredDevice, public["device_id"])
        if box and box.signing_public_key != public["signing_public_key"]:
            raise ValueError("Controller already belongs to another installation")
        if box:
            return {"certificate": box.certificate}
        os.environ["FLEET_POLICY_PUBLIC_KEY"] = base64.b64encode(subprocess.check_output(
            ["openssl", "pkey", "-in", "/state/policy.key", "-pubout", "-outform", "DER"])[-32:]).decode()
        doc = invitation_document(db, public["device_id"], public["address"], "admin", "bootstrap")
        db.commit()
        return doc


if __name__ == "__main__":
    if sys.argv[1] == "init":
        BrowserCertificate.metadata.create_all(database())
    elif sys.argv[1] == "bootstrap":
        print(json.dumps({"enrollment": bootstrap(), "ca": Path("/state/group.crt").read_text()}))
